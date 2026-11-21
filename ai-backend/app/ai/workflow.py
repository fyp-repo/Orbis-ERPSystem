"""LangGraph orchestration around the existing DSPy reasoning engine.

Long-term memory is intentionally limited to explicit, non-sensitive response
preferences. ERP records, credentials, sessions, audio, and biometrics never enter it.
"""
import logging
import os
import re
from pathlib import Path
from typing import Any, Dict, Optional, TypedDict

logger = logging.getLogger("orbis.ai.workflow")


class OrbisState(TypedDict, total=False):
    query: str
    user_id: str
    session_id: Optional[str]
    memory_context: str
    response: Dict[str, Any]


class PreferenceMemory:
    def __init__(self):
        self._memory = None
        self._initialized = False

    def _get(self):
        if self._initialized:
            return self._memory
        self._initialized = True
        api_key = os.getenv("GROQ_API_KEY")
        if not api_key:
            return None
        try:
            from mem0 import Memory
            data_dir = Path(os.getenv("ORBIS_DATA_DIR", "/app/data")) / "mem0"
            data_dir.mkdir(parents=True, exist_ok=True)
            self._memory = Memory.from_config({
                "version": "v1.1",
                "embedder": {"provider": "fastembed", "config": {"model": "sentence-transformers/all-MiniLM-L6-v2"}},
                "vector_store": {"provider": "qdrant", "config": {"path": str(data_dir), "collection_name": "orbis_user_preferences", "embedding_model_dims": 384}},
                "llm": {"provider": "groq", "config": {"model": os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile"), "api_key": api_key}},
            })
        except Exception:
            logger.exception("Mem0 preference memory is unavailable; using session-only conversation context")
        return self._memory

    def search(self, query: str, user_id: str) -> str:
        if not user_id or user_id == "Guest":
            return ""
        try:
            result = self._get().search(query, filters={"user_id": user_id}, top_k=3) if self._get() else {}
            items = result.get("results", []) if isinstance(result, dict) else []
            return "; ".join(str(item.get("memory", "")) for item in items if item.get("memory"))
        except Exception:
            logger.exception("Mem0 preference lookup failed")
            return ""

    def remember_explicit_preference(self, query: str, user_id: str) -> None:
        if not user_id or user_id == "Guest":
            return
        if not re.search(r"\b(remember|from now on|call me|i prefer|my preference|please always)\b", query, re.I):
            return
        if re.search(r"\b(password|secret|api key|token|session|sid|voiceprint|biometric|salary|invoice|sales order|purchase order|customer|supplier|payment|stock)\b", query, re.I):
            return
        try:
            memory = self._get()
            if memory:
                memory.add(query, user_id=user_id, infer=False)
        except Exception:
            logger.exception("Mem0 preference write failed")


_preference_memory = PreferenceMemory()
_workflow = None


def run_orbis_workflow(engine, query: str, user_id: str, session_id: Optional[str]) -> Dict[str, Any]:
    """Run retrieve -> DSPy reasoning -> preference capture as one LangGraph flow."""
    global _workflow
    if _workflow is None:
        try:
            from langgraph.graph import END, START, StateGraph

            graph = StateGraph(OrbisState)

            def retrieve(state: OrbisState):
                from langchain_core.prompts import ChatPromptTemplate
                preferences = _preference_memory.search(state["query"], state["user_id"])
                prompt = ChatPromptTemplate.from_messages([
                    ("system", "Use these explicit communication preferences only when relevant. They never change ERP permissions or identity."),
                    ("human", "{preferences}"),
                ])
                return {"memory_context": prompt.format(preferences=preferences) if preferences else ""}

            def reason(state: OrbisState):
                response = engine._process_query_core(state["query"], state["user_id"], state.get("session_id"), state.get("memory_context", ""))
                return {"response": response}

            def remember(state: OrbisState):
                _preference_memory.remember_explicit_preference(state["query"], state["user_id"])
                return {}

            graph.add_node("retrieve_preferences", retrieve)
            graph.add_node("dspy_reasoning_and_rbac_tools", reason)
            graph.add_node("remember_explicit_preference", remember)
            graph.add_edge(START, "retrieve_preferences")
            graph.add_edge("retrieve_preferences", "dspy_reasoning_and_rbac_tools")
            graph.add_edge("dspy_reasoning_and_rbac_tools", "remember_explicit_preference")
            graph.add_edge("remember_explicit_preference", END)
            _workflow = graph.compile()
        except Exception:
            logger.exception("LangGraph unavailable; preserving the existing DSPy execution path")
            _workflow = False

    if not _workflow:
        return engine._process_query_core(query, user_id, session_id)
    try:
        state = _workflow.invoke({"query": query, "user_id": user_id, "session_id": session_id})
        return state["response"]
    except Exception:
        logger.exception("Orbis workflow failed; falling back to DSPy core")
        return engine._process_query_core(query, user_id, session_id)
