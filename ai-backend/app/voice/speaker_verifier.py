"""
OrbisERP Voice Pipeline — Speaker Identification & Voice Biometrics
===================================================================
Uses genuine SpeechBrain ECAPA-TDNN (speechbrain/spkrec-ecapa-voxceleb)
to generate 192-dimensional speaker voiceprints and verify identity
using cosine similarity. Fails closed if ECAPA cannot load.
Persists profiles in local SQLite database (voice_profiles.db).
"""

import os
import shutil
import sqlite3
import logging
import numpy as np
import torch
from pathlib import Path
from typing import Optional, Tuple, Dict, Any, List
from app.core.config import settings

logger = logging.getLogger("orbis.voice.speaker_verifier")

AI_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = Path(os.environ.get("ORBIS_DATA_DIR", AI_BACKEND_DIR))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "voice_profiles.db"
LOCAL_ECAPA_DIR = AI_BACKEND_DIR / "models" / "ecapa"


def _count_profiles_in_db(path: Path) -> int:
    """Safely checks how many active profiles are in an SQLite database file."""
    if not path.is_file():
        return 0
    try:
        with sqlite3.connect(path) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='voice_profiles'")
            if not cursor.fetchone():
                return 0
            cursor.execute("SELECT COUNT(*) FROM voice_profiles WHERE is_active = 1")
            row = cursor.fetchone()
            return int(row[0]) if row else 0
    except Exception:
        return 0


def resolve_voice_db_path(custom_path: Optional[Path] = None) -> Path:
    """
    Robustly resolves the authoritative voice_profiles.db path without risking profile loss.
    Candidate resolution order:
    1. Explicit custom_path if provided.
    2. Candidate locations:
       - DATA_DIR / "voice_profiles.db"
       - AI_BACKEND_DIR / "voice_profiles.db"
       - AI_BACKEND_DIR / "data" / "voice_profiles.db"
    3. If any database contains active enrolled voice profiles, select the one with active profiles.
       If one has profiles and another is empty or missing, synchronize the populated database
       so profiles are preserved regardless of future working directory or ORBIS_DATA_DIR changes.
    4. Defaults to DATA_DIR / "voice_profiles.db".
    """
    if custom_path is not None and str(custom_path) != str(DB_PATH):
        p = Path(custom_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    candidates = [
        DATA_DIR / "voice_profiles.db",
        AI_BACKEND_DIR / "voice_profiles.db",
        AI_BACKEND_DIR / "data" / "voice_profiles.db",
    ]
    seen = set()
    unique_candidates = []
    for c in candidates:
        try:
            resolved = c.resolve()
        except Exception:
            resolved = c
        if resolved not in seen:
            seen.add(resolved)
            unique_candidates.append(c)

    best_path = unique_candidates[0]
    max_profiles = -1

    for cand in unique_candidates:
        if cand.is_file():
            count = _count_profiles_in_db(cand)
            if count > max_profiles:
                max_profiles = count
                best_path = cand

    # If the chosen best_path has profiles, sync to other existing candidate directories if empty
    if max_profiles > 0 and best_path.is_file():
        for cand in unique_candidates:
            if cand != best_path:
                cand_count = _count_profiles_in_db(cand)
                if cand_count == 0:
                    try:
                        cand.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(best_path, cand)
                        logger.info("Synchronized voice_profiles.db from '%s' to '%s'", best_path, cand)
                    except Exception as e:
                        logger.warning("Could not sync voice_profiles.db to '%s': %s", cand, e)

    best_path.parent.mkdir(parents=True, exist_ok=True)
    return best_path


class SpeakerVerifier:
    """Manages voice biometrics, ECAPA-TDNN feature extraction, and speaker matching."""

    _instance = None
    _classifier = None
    _model_loaded: bool = False
    _model_load_error: Optional[str] = None
    _embedding_dimension: int = 192
    _device: str = "cpu"
    _model_name: str = "speechbrain/spkrec-ecapa-voxceleb"

    def __init__(
        self,
        db_path: Optional[Path] = None,
        threshold: Optional[float] = None,
        margin: Optional[float] = None,
    ):
        self.db_path = resolve_voice_db_path(db_path)
        self.threshold = (
            threshold
            if threshold is not None
            else settings.orbis_voice_similarity_threshold
        )
        self.margin = (
            margin
            if margin is not None
            else settings.orbis_voice_ambiguity_margin
        )
        self._init_db()
        self._ensure_ecapa_loaded()
        active_count = len(self.list_enrolled_users())
        logger.info(
            "SpeakerVerifier initialized: db_path='%s', active_profiles=%d, threshold=%.2f, margin=%.2f",
            self.db_path,
            active_count,
            self.threshold,
            self.margin,
        )

    @property
    def biometric_engine(self) -> str:
        """Returns the biometric engine description."""
        if self._model_loaded:
            return "SpeechBrain ECAPA-TDNN (neural)"
        return "Uninitialized / Biometric Engine Offline"

    @property
    def engine_name(self) -> str:
        """Alias for biometric_engine."""
        return self.biometric_engine

    @property
    def model_loaded(self) -> bool:
        return self._model_loaded

    @property
    def model_load_error(self) -> Optional[str]:
        return self._model_load_error

    @property
    def embedding_dimension(self) -> int:
        return self._embedding_dimension

    @property
    def device(self) -> str:
        return self._device

    @property
    def model_name(self) -> str:
        return self._model_name

    def _init_db(self):
        """Initializes SQLite schema for voice biometrics with automatic migration."""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS voice_profiles (
                    user_id TEXT PRIMARY KEY,
                    embedding BLOB NOT NULL,
                    sample_count INTEGER NOT NULL DEFAULT 1,
                    consistency_score REAL DEFAULT 1.0,
                    session_id TEXT,
                    enrolled_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_verified_at TIMESTAMP,
                    is_active INTEGER DEFAULT 1
                )
            """)
            cursor.execute("PRAGMA table_info(voice_profiles)")
            cols = [col[1] for col in cursor.fetchall()]
            if "consistency_score" not in cols:
                cursor.execute("ALTER TABLE voice_profiles ADD COLUMN consistency_score REAL DEFAULT 1.0")
            if "session_id" not in cols:
                cursor.execute("ALTER TABLE voice_profiles ADD COLUMN session_id TEXT")
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS voice_profile_audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    occurred_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            conn.commit()

    def _ensure_ecapa_loaded(self):
        """Loads SpeechBrain ECAPA-TDNN from local model directory or caches it."""
        if SpeakerVerifier._classifier is not None:
            self._model_loaded = True
            return

        try:
            from speechbrain.inference.speaker import EncoderClassifier
            from speechbrain.utils.fetching import LocalStrategy

            if LOCAL_ECAPA_DIR.exists() and (LOCAL_ECAPA_DIR / "hyperparams.yaml").exists():
                # Load directly from local model directory without network
                SpeakerVerifier._classifier = EncoderClassifier.from_hparams(
                    source=str(LOCAL_ECAPA_DIR),
                    savedir=str(LOCAL_ECAPA_DIR),
                    run_opts={"device": self._device},
                )
            else:
                # First-time download using LocalStrategy.COPY for Windows compatibility
                LOCAL_ECAPA_DIR.mkdir(parents=True, exist_ok=True)
                SpeakerVerifier._classifier = EncoderClassifier.from_hparams(
                    source=self._model_name,
                    savedir=str(LOCAL_ECAPA_DIR),
                    run_opts={"device": self._device},
                    local_strategy=LocalStrategy.COPY,
                )

            SpeakerVerifier._model_loaded = True
            SpeakerVerifier._model_load_error = None
        except Exception as e:
            SpeakerVerifier._classifier = None
            SpeakerVerifier._model_loaded = False
            SpeakerVerifier._model_load_error = str(e)

    def extract_embedding(self, audio_float32: np.ndarray) -> np.ndarray:
        """
        Extracts a normalized 192-dimensional speaker embedding vector from 16kHz audio.
        FAILS CLOSED if ECAPA-TDNN is not loaded.
        """
        if not self._model_loaded or SpeakerVerifier._classifier is None:
            raise RuntimeError(
                f"ECAPA-TDNN biometric model is not loaded: {self._model_load_error or 'Model offline'}. "
                "Biometric authentication cannot proceed."
            )

        if len(audio_float32) < 4000:  # Less than 0.25s
            raise ValueError("Audio segment too short for speaker biometric extraction (minimum 0.25s required)")

        tensor = torch.from_numpy(audio_float32).unsqueeze(0)  # Shape [1, T]
        with torch.no_grad():
            embeddings = SpeakerVerifier._classifier.encode_batch(tensor)
            emb_np = embeddings.squeeze().cpu().numpy().astype(np.float32)

        # Ensure 1D 192-dim array
        if emb_np.ndim > 1:
            emb_np = emb_np.squeeze()

        # L2 Normalize
        norm = np.linalg.norm(emb_np)
        if norm > 1e-6:
            emb_np = emb_np / norm
        else:
            raise ValueError("Extracted embedding vector norm is zero")

        return emb_np

    @staticmethod
    def cosine_similarity(emb1: np.ndarray, emb2: np.ndarray) -> float:
        """Computes cosine similarity between two normalized 192-dim embeddings."""
        norm1 = np.linalg.norm(emb1)
        norm2 = np.linalg.norm(emb2)
        if norm1 < 1e-6 or norm2 < 1e-6:
            return 0.0
        return float(np.dot(emb1, emb2) / (norm1 * norm2))

    compute_similarity = cosine_similarity

    @staticmethod
    def canonical_user_key(user_id: str) -> str:
        """Returns normalized canonical key for a user profile identifier."""
        return (user_id or "").strip().lower()

    def get_user_embedding(self, user_id: str) -> Optional[np.ndarray]:
        """Retrieves normalized 192-dim ECAPA embedding for a specific user from database."""
        if not user_id:
            return None
        clean_id = user_id.strip()
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT embedding FROM voice_profiles WHERE lower(user_id) = lower(?) AND is_active = 1",
                (clean_id,),
            )
            row = cursor.fetchone()
            if not row and "@" in clean_id:
                # Also try username prefix (e.g. hr.manager from hr.manager@orbis.test)
                prefix = clean_id.split("@")[0]
                cursor.execute(
                    "SELECT embedding FROM voice_profiles WHERE lower(user_id) = lower(?) AND is_active = 1",
                    (prefix,),
                )
                row = cursor.fetchone()
            elif not row and "@" not in clean_id:
                # Also try user with domain (e.g. clean_id@orbis.test)
                cursor.execute(
                    "SELECT embedding FROM voice_profiles WHERE lower(user_id) LIKE lower(?) AND is_active = 1",
                    (f"{clean_id}@%",),
                )
                row = cursor.fetchone()

            if row and row[0]:
                emb = np.frombuffer(row[0], dtype=np.float32).copy()
                if emb.size == self._embedding_dimension and np.all(np.isfinite(emb)):
                    norm = np.linalg.norm(emb)
                    if norm > 1e-6:
                        return (emb / norm).astype(np.float32)
                    logger.warning("Skipping zero-norm stored voice embedding for user '%s'", user_id)
        return None

    def is_user_enrolled(self, user_id: str) -> bool:
        """Checks if an active voice profile exists for the specified ERPNext user."""
        return self.get_user_embedding(user_id) is not None

    def verify_speaker(self, user_id: str, audio_float32: np.ndarray) -> Dict[str, Any]:
        """
        Performs 1:1 biometric speaker verification for a specific ERPNext user.
        Compares incoming audio embedding directly against user's stored voice profile.
        """
        if not self._model_loaded:
            return {
                "is_verified": False,
                "user_id": user_id,
                "score": 0.0,
                "threshold": self.threshold,
                "error": f"ECAPA-TDNN offline: {self._model_load_error}",
                "biometric_engine": self.biometric_engine,
            }

        profile_emb = self.get_user_embedding(user_id)
        if profile_emb is None:
            return {
                "is_verified": False,
                "user_id": user_id,
                "score": 0.0,
                "threshold": self.threshold,
                "not_enrolled": True,
                "error": f"No enrolled voice profile found for user '{user_id}'.",
                "biometric_engine": self.biometric_engine,
            }

        try:
            incoming_emb = self.extract_embedding(audio_float32)
        except Exception as e:
            return {
                "is_verified": False,
                "user_id": user_id,
                "score": 0.0,
                "threshold": self.threshold,
                "error": f"Embedding extraction failed: {e}",
                "biometric_engine": self.biometric_engine,
            }

        score = float(self.cosine_similarity(incoming_emb, profile_emb))
        is_verified = bool(score >= self.threshold)

        logger.info(
            f"[SpeakerVerifier] 1:1 verify_speaker user='{user_id}' score={score:.4f} threshold={self.threshold:.4f} verified={is_verified}"
        )

        return {
            "is_verified": is_verified,
            "user_id": user_id,
            "score": round(score, 4),
            "threshold": self.threshold,
            "biometric_engine": self.biometric_engine,
            "embedding_dimension": self._embedding_dimension,
        }

    def identify_speaker(self, audio_float32: np.ndarray) -> Dict[str, Any]:
        """
        Identifies whether incoming audio matches an enrolled ERPNext speaker profile.
        Returns match status, highest scoring user, similarity score, and threshold.
        """
        if not self._model_loaded:
            return {
                "is_identified": False,
                "user_id": None,
                "score": 0.0,
                "threshold": self.threshold,
                "error": f"ECAPA-TDNN offline: {self._model_load_error}",
                "biometric_engine": self.biometric_engine,
            }

        try:
            incoming_emb = self.extract_embedding(audio_float32)
        except Exception as e:
            return {
                "is_identified": False,
                "user_id": None,
                "score": 0.0,
                "threshold": self.threshold,
                "error": f"Embedding extraction failed: {e}",
                "biometric_engine": self.biometric_engine,
            }

        enrolled = self.get_all_active_profiles()
        if not enrolled:
            return {
                "is_identified": False,
                "user_id": None,
                "score": 0.0,
                "threshold": self.threshold,
                "message": "No voice profiles enrolled in system",
                "biometric_engine": self.biometric_engine,
            }

        # Score against all active profiles, grouping by canonical user key
        user_scores: Dict[str, float] = {}
        for user_id, profile_emb in enrolled.items():
            score = self.cosine_similarity(incoming_emb, profile_emb)
            ckey = self.canonical_user_key(user_id)
            if ckey not in user_scores or score > user_scores[ckey]:
                user_scores[ckey] = score

        scored = [(u, s) for u, s in user_scores.items()]
        scored.sort(key=lambda x: x[1], reverse=True)
        best_user, best_score = scored[0]

        # Check for ambiguity if multiple distinct profiles exist
        is_ambiguous = False
        second_user = None
        second_score = 0.0
        margin = 1.0
        ambiguous_candidates = []

        if len(scored) > 1:
            second_user, second_score = scored[1]
            margin = round(float(best_score - second_score), 4)
            # Ambiguity occurs if top match exceeds threshold, runner-up also nears threshold,
            # and difference between them is narrower than the configured ambiguity margin
            if (
                best_score >= self.threshold
                and second_score >= (self.threshold - self.margin)
                and margin < self.margin
                and best_user != second_user
            ):
                is_ambiguous = True
                ambiguous_candidates = [best_user, second_user]

        is_identified = bool(best_score >= self.threshold and not is_ambiguous)

        top_matches = [
            {"user_id": u, "score": round(float(s), 4)}
            for u, s in scored
            if s >= max(0.40, self.threshold - 0.15)
        ]

        logger.info(
            f"[SpeakerVerifier] incoming embedding: best_match='{best_user}' score={best_score:.4f}, "
            f"runner_up='{second_user}' score={second_score:.4f}, margin={margin:.4f}, "
            f"threshold={self.threshold:.4f}, margin_threshold={self.margin:.4f}, "
            f"identified={is_identified}, ambiguous={is_ambiguous}"
        )

        result = {
            "is_identified": is_identified,
            "is_ambiguous": is_ambiguous,
            "user_id": best_user if is_identified else None,
            "candidate_user": best_user if best_score >= (self.threshold - 0.05) else None,
            "score": round(float(best_score), 4),
            "second_score": round(float(second_score), 4) if second_user else None,
            "margin": margin,
            "threshold": self.threshold,
            "ambiguity_margin": self.margin,
            "top_matches": top_matches,
            "ambiguous_candidates": ambiguous_candidates,
            "biometric_engine": self.biometric_engine,
            "embedding_dimension": self._embedding_dimension,
        }
        if is_ambiguous:
            result["ambiguity_reason"] = (
                f"Multiple speaker profiles closely matched your voice: '{best_user}' ({best_score:.4f}) and "
                f"'{second_user}' ({second_score:.4f}) within margin {margin:.4f} < {self.margin:.4f}. Access denied."
            )
        return result

    def enroll_speaker(self, user_id: str, audio_samples: List[np.ndarray], session_id: Optional[str] = None) -> Dict[str, Any]:
        """
        Enrolls a speaker using up to 5 voice samples.
        Extracts 192-dim ECAPA embeddings for each sample, verifies intra-sample consistency,
        computes the averaged normalized embedding, and saves to voice_profiles.db.
        """
        if not self._model_loaded:
            raise RuntimeError(f"ECAPA-TDNN offline: {self._model_load_error}")

        if not audio_samples or len(audio_samples) < 3:
            raise ValueError("Minimum of 3 voice samples required for enrollment (5 recommended)")

        embeddings = []
        for i, sample in enumerate(audio_samples):
            emb = self.extract_embedding(sample)
            embeddings.append(emb)

        # Compute intra-speaker consistency score across samples
        if len(embeddings) > 1:
            pair_scores = []
            for i in range(len(embeddings)):
                for j in range(i + 1, len(embeddings)):
                    pair_scores.append(self.cosine_similarity(embeddings[i], embeddings[j]))
            consistency_score = float(np.mean(pair_scores))
            if consistency_score < 0.55:
                # If 4 or 5 samples provided, check if a single transient noise artifact skewed one sample
                if len(embeddings) >= 4:
                    sample_means = []
                    for i in range(len(embeddings)):
                        others = [self.cosine_similarity(embeddings[i], embeddings[j]) for j in range(len(embeddings)) if j != i]
                        sample_means.append((i, float(np.mean(others))))
                    sample_means.sort(key=lambda x: x[1])
                    worst_idx, worst_sim = sample_means[0]
                    # If removing the single worst outlier yields high consistency (>= 0.60), keep consistent subset
                    filtered_embs = [embeddings[i] for i in range(len(embeddings)) if i != worst_idx]
                    f_pairs = []
                    for i in range(len(filtered_embs)):
                        for j in range(i + 1, len(filtered_embs)):
                            f_pairs.append(self.cosine_similarity(filtered_embs[i], filtered_embs[j]))
                    filtered_consistency = float(np.mean(f_pairs))
                    if filtered_consistency >= 0.60:
                        embeddings = filtered_embs
                        consistency_score = filtered_consistency
                    else:
                        raise ValueError(
                            f"Intra-speaker voice consistency score {consistency_score:.2f} is below minimum 0.55. "
                            "Samples sound inconsistent or excessively noisy. Please re-record cleanly."
                        )
                else:
                    raise ValueError(
                        f"Intra-speaker voice consistency score {consistency_score:.2f} is below minimum 0.55. "
                        "Samples sound inconsistent or excessively noisy. Please re-record cleanly."
                    )
        else:
            consistency_score = 1.0

        # Mean normalized embedding across all samples
        mean_emb = np.mean(embeddings, axis=0)
        norm = np.linalg.norm(mean_emb)
        if norm > 1e-6:
            mean_emb = mean_emb / norm

        canonical_id = self.canonical_user_key(user_id)

        # Collision Check: Prevent duplicate voiceprints across different employee accounts
        existing_profiles = self.get_all_active_profiles()
        for existing_user, existing_emb in existing_profiles.items():
            if self.canonical_user_key(existing_user) != canonical_id:
                cross_sim = self.cosine_similarity(mean_emb, existing_emb)
                if cross_sim >= 0.72:
                    raise ValueError(
                        f"Biometric voice collision: Incoming voiceprint closely matches already enrolled "
                        f"profile '{existing_user}' with similarity {cross_sim:.4f} (>= 0.72). "
                        "Every employee must register a distinct, genuine voiceprint."
                    )

        # Save to database
        emb_bytes = mean_emb.astype(np.float32).tobytes()
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO voice_profiles (user_id, embedding, sample_count, consistency_score, session_id, is_active)
                VALUES (?, ?, ?, ?, ?, 1)
                ON CONFLICT(user_id) DO UPDATE SET
                    embedding = excluded.embedding,
                    sample_count = excluded.sample_count,
                    consistency_score = excluded.consistency_score,
                    session_id = COALESCE(excluded.session_id, voice_profiles.session_id),
                    enrolled_at = CURRENT_TIMESTAMP,
                    is_active = 1
            """, (canonical_id, emb_bytes, len(embeddings), consistency_score, session_id))
            conn.commit()

        return {
            "success": True,
            "user_id": canonical_id,
            "samples_enrolled": len(embeddings),
            "consistency_score": round(consistency_score, 4),
            "similarity_threshold": self.threshold,
            "embedding_dimension": self._embedding_dimension,
            "biometric_engine": self.biometric_engine,
        }

    enroll_voice_profile = enroll_speaker

    def update_user_session(self, user_id: str, session_id: str):
        """Updates the active Frappe session ID (sid) associated with an enrolled user."""
        if not user_id or not session_id:
            return
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE voice_profiles SET session_id = ?, last_verified_at = CURRENT_TIMESTAMP WHERE lower(user_id) = lower(?)",
                (session_id.strip(), user_id.strip()),
            )
            conn.commit()

    def clear_user_session(self, user_id: str, session_id: Optional[str] = None) -> bool:
        """Forget the profile's ERP session when that user logs out."""
        if not user_id:
            return False
        with sqlite3.connect(self.db_path) as conn:
            if session_id:
                cursor = conn.execute(
                    "UPDATE voice_profiles SET session_id = NULL WHERE lower(user_id) = lower(?) AND session_id = ? AND is_active = 1",
                    (user_id.strip(), session_id.strip()),
                )
            else:
                cursor = conn.execute(
                    "UPDATE voice_profiles SET session_id = NULL WHERE lower(user_id) = lower(?) AND is_active = 1",
                    (user_id.strip(),),
                )
            if cursor.rowcount:
                conn.execute(
                    "INSERT INTO voice_profile_audit (user_id, action, actor) VALUES (?, 'session_cleared', ?)",
                    (user_id.strip(), user_id.strip()),
                )
            conn.commit()
            return cursor.rowcount > 0

    def get_user_session(self, user_id: str) -> Optional[str]:
        """Retrieves stored Frappe session ID (sid) for an enrolled user."""
        if not user_id:
            return None
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT session_id FROM voice_profiles WHERE lower(user_id) = lower(?) AND is_active = 1", (user_id.strip(),))
            row = cursor.fetchone()
            if row and row[0]:
                return row[0]
        return None

    def get_all_active_profiles(self) -> Dict[str, np.ndarray]:
        """Retrieves all active enrolled speaker embeddings from database."""
        profiles = {}
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT user_id, embedding FROM voice_profiles WHERE is_active = 1")
            for user_id, blob in cursor.fetchall():
                emb = np.frombuffer(blob, dtype=np.float32).copy()
                if emb.size != self._embedding_dimension or not np.all(np.isfinite(emb)):
                    logger.warning("Skipping invalid stored voice embedding for profile '%s'", user_id)
                    continue
                norm = np.linalg.norm(emb)
                if norm <= 1e-6:
                    logger.warning("Skipping zero-norm stored voice embedding for profile '%s'", user_id)
                    continue
                emb = (emb / norm).astype(np.float32)
                profiles[user_id] = emb
        return profiles

    def list_enrolled_users(self) -> List[str]:
        """Lists user IDs of enrolled profiles."""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT user_id FROM voice_profiles WHERE is_active = 1")
            return [row[0] for row in cursor.fetchall()]

    def delete_profile(self, user_id: str) -> bool:
        """De-enrolls a profile while preserving a minimal admin audit record."""
        return self.de_enroll_profile(user_id, "system")

    def list_profile_metadata(self) -> List[Dict[str, Any]]:
        """List enrolled profile metadata without exposing biometric vectors or SIDs."""
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute("SELECT user_id, sample_count, consistency_score, enrolled_at, last_verified_at, is_active FROM voice_profiles ORDER BY user_id").fetchall()
            return [dict(row) for row in rows]

    def de_enroll_profile(self, user_id: str, actor: str) -> bool:
        if not user_id or not actor:
            return False
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute("UPDATE voice_profiles SET embedding = X'', session_id = NULL, is_active = 0 WHERE lower(user_id) = lower(?) AND is_active = 1", (user_id.strip(),))
            if cursor.rowcount:
                conn.execute("INSERT INTO voice_profile_audit (user_id, action, actor) VALUES (?, 'de_enrolled', ?)", (user_id.strip(), actor.strip()))
            conn.commit()
            return cursor.rowcount > 0

    def list_profile_audit(self, limit: int = 100) -> List[Dict[str, Any]]:
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute("SELECT user_id, action, actor, occurred_at FROM voice_profile_audit ORDER BY id DESC LIMIT ?", (max(1, min(limit, 500)),)).fetchall()
            return [dict(row) for row in rows]
