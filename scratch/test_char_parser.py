import re

PHONETIC_ALPHABET = {
    "alpha": "a", "bravo": "b", "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h", "india": "i", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m", "november": "n", "oscar": "o",
    "papa": "p", "quebec": "q", "romeo": "r", "sierra": "s", "tango": "t",
    "uniform": "u", "victor": "v", "whiskey": "w", "x-ray": "x", "yankee": "y", "zulu": "z"
}

DIGITS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9"
}

SYMBOLS = {
    "dot": ".", "period": ".", "point": ".",
    "at": "@", "at sign": "@", "at the rate": "@", "at the rate of": "@",
    "underscore": "_", "under score": "_",
    "hyphen": "-", "dash": "-", "minus": "-",
    "exclamation": "!", "exclamation mark": "!", "bang": "!",
    "hash": "#", "pound": "#",
    "dollar": "$", "percent": "%", "ampersand": "&", "asterisk": "*", "star": "*",
    "plus": "+", "question mark": "?", "question": "?"
}

def parse_character_sequence(raw_text: str, mode: str = "email", current_value: str = ""):
    cleaned = raw_text.strip().rstrip(".")
    lower_text = cleaned.lower()

    # 1. Check correction commands
    if re.search(r"\b(repeat that character|repeat character|repeat the character|what was that character|repeat)\b", lower_text):
        last_char = current_value[-1] if current_value else ""
        return {
            "status": "command",
            "command": "repeat",
            "last_char": last_char,
            "response_text": f"The last character was {last_char}." if last_char else "No characters entered yet."
        }
    if re.search(r"\b(correct the email|correct email|clear email|start email again|restart email)\b", lower_text):
        return {
            "status": "command",
            "command": "correct_email",
            "updated_value": "",
            "response_text": "Email cleared. Please say your email address, one character at a time."
        }
    if re.search(r"\b(start the password again|start password again|clear password|correct password|restart password)\b", lower_text):
        return {
            "status": "command",
            "command": "start_password_again",
            "updated_value": "",
            "response_text": "Password cleared. Please say your password, one character at a time."
        }
    if re.search(r"\b(backspace|delete that|delete last character|remove character|undo)\b", lower_text):
        new_val = current_value[:-1] if current_value else ""
        return {
            "status": "command",
            "command": "backspace",
            "updated_value": new_val,
            "response_text": "Removed last character."
        }
    if re.search(r"\b(confirm|confirm email|yes that is right|looks good|that is correct|done)\b", lower_text):
        return {
            "status": "command",
            "command": "confirm",
            "updated_value": current_value,
            "response_text": "Email confirmed."
        }

    # 2. Tokenize and map characters
    # Normalize symbols first
    working_text = cleaned
    for sym_word, sym in SYMBOLS.items():
        working_text = re.sub(rf"\b{re.escape(sym_word)}\b", f" {sym} ", working_text, flags=re.IGNORECASE)

    tokens = working_text.split()
    chars = []
    capital_next = False
    for token in tokens:
        low = token.lower()
        if low in ["capital", "uppercase", "upper"]:
            capital_next = True
            continue
        if token in SYMBOLS.values():
            chars.append(token)
            capital_next = False
        elif low in PHONETIC_ALPHABET:
            ch = PHONETIC_ALPHABET[low]
            chars.append(ch.upper() if capital_next else ch)
            capital_next = False
        elif low in DIGITS:
            chars.append(DIGITS[low])
            capital_next = False
        elif len(token) == 1:
            ch = token.upper() if capital_next else token
            chars.append(ch)
            capital_next = False
        else:
            # Word token
            for i, ch in enumerate(token):
                if ch.isalnum() or ch in "@._-!#$%&*+?":
                    if i == 0 and capital_next:
                        chars.append(ch.upper())
                    else:
                        chars.append(ch)
            capital_next = False

    recognized_str = "".join(chars)
    if mode == "email":
        recognized_str = recognized_str.lower()
    updated = current_value + recognized_str

    readback = ""
    if mode == "email" and "@" in updated and "." in updated:
        readback = f"Email entered as {updated}. Please say confirm, or correct the email."

    return {
        "status": "success",
        "command": "append",
        "recognized": recognized_str,
        "updated_value": updated,
        "readback": readback
    }

if __name__ == "__main__":
    t1 = parse_character_sequence("h r dot manager at orbis dot test", mode="email")
    print("Test 1 (Email):", t1)
    t2 = parse_character_sequence("repeat that character", mode="email", current_value="hr.manager@orbis.test")
    print("Test 2 (Repeat):", t2)
    t3 = parse_character_sequence("correct the email", mode="email", current_value="wrong@test.com")
    print("Test 3 (Correct):", t3)
    t4 = parse_character_sequence("T e s t P a s s one two three exclamation", mode="password")
    print("Test 4 (Password):", t4)
    t5 = parse_character_sequence("start the password again", mode="password", current_value="TestPass123!")
    print("Test 5 (Start pwd again):", t5)
