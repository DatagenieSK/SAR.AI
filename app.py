import hmac, json, math, os, re, sys, threading
from functools import lru_cache
import ollama
from clause_search import ClauseSearch, load as load_clauses
from pathlib import Path
from flask import Flask, Response, render_template, request, send_file
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parent
PDF = ROOT / os.environ.get("HR_MANUAL_PATH", "HR Policy Manual 2026_20.03.26.pdf")
if "HR_MANUAL_PATH" not in os.environ and not PDF.is_file():
    PDF = ROOT / "manual.pdf"
PAGES = ""  # e.g. "42-80, 170-180" (PDF viewer page numbers). Empty = all pages.
INDEX = ROOT / "index.json"
EMBED = "nomic-embed-text"
MODELS = {"qwen2.5:7b": "Verified excerpts"}
TEXT_MODEL = next(iter(MODELS))
SIZE, OVERLAP, TOP_K = 900, 150, 5
HISTORY_LIMIT = 4
PASSWORD = os.environ.get("HR_PASSWORD")
UNKNOWN = "This is not covered in the policy manual."
UNVERIFIED = "I couldn't verify an answer from the retrieved policy excerpts."
def words(text):
    return re.findall(r"[a-z0-9]+", text.lower())


def embed(texts):
    vectors = ollama.embed(model=EMBED, input=texts)["embeddings"]
    normalized = []
    for vector in vectors:
        norm = math.sqrt(sum(value * value for value in vector)) or 1
        normalized.append([value / norm for value in vector])
    return normalized


def wanted(total):
    if not PAGES.strip():
        return range(1, total + 1)
    out = []
    for part in PAGES.split(","):
        a, _, b = part.strip().partition("-")
        out += range(int(a), min(int(b or a), total) + 1)
    return out


def verified_answer(answer, evidence, candidates):
    if not answer or not evidence:
        return None
    excerpts = []
    for source in evidence:
        if type(source) is not int or not 1 <= source <= len(candidates):
            return None
        chunk = candidates[source - 1]
        excerpt = {"page": chunk["page"], "text": chunk["text"]}
        if excerpt not in excerpts:
            excerpts.append(excerpt)
    pages = dict.fromkeys(str(c["page"]) for c in excerpts)
    label = "PDF page" if len(pages) == 1 else "PDF pages"
    return {"token": f"{answer} ({label} {', '.join(pages)})", "pages": excerpts}


def load_index():
    if not os.path.exists(PDF):
        sys.exit(f"Manual not found at {PDF}. Set HR_MANUAL_PATH to your PDF.")
    stat = os.stat(PDF)
    key = f"page-chunks-v2-{PDF.resolve()}-{stat.st_size}-{stat.st_mtime_ns}-{PAGES}-{SIZE}-{OVERLAP}-{EMBED}"
    try:
        with INDEX.open(encoding="utf-8") as f:
            data = json.load(f)
        if data["key"] == key and data["chunks"]:
            return data["chunks"]
    except (FileNotFoundError, ValueError, KeyError, TypeError):
        pass
    pages = PdfReader(PDF).pages
    chunks = []
    for n in wanted(len(pages)):
        body = re.sub(r"\s+", " ", pages[n - 1].extract_text() or "").strip()
        for i in range(0, len(body), SIZE - OVERLAP):
            chunks.append({"page": n, "text": body[i:i + SIZE]})
            if i + SIZE >= len(body):
                break
    if not chunks:
        sys.exit("No text found. Check PAGES, or the PDF is a scanned image.")
    for i in range(0, len(chunks), 32):
        batch = chunks[i:i + 32]
        for c, v in zip(batch, embed(["search_document: " + c["text"] for c in batch])):
            c["vector"] = v
        print(f"Indexed {i + len(batch)}/{len(chunks)}")
    pending = INDEX.with_suffix(".tmp")
    with pending.open("w", encoding="utf-8") as f:
        json.dump({"key": key, "chunks": chunks}, f)
    pending.replace(INDEX)
    return chunks


app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 32_000
lock = threading.Lock()  # one answer at a time, so your PC is not overloaded
chunks = []


@app.before_request
def login():
    auth = request.authorization
    if not (PASSWORD and auth and hmac.compare_digest((auth.password or "").encode(), PASSWORD.encode())):
        return Response("Password needed", 401, {"WWW-Authenticate": 'Basic realm="HR"'})


@app.get("/")
def home():
    return render_template("index.html", models=MODELS)


@app.get("/health")
def health():
    try:
        ollama.list()
        return {"ok": True, "ollama": True}
    except Exception:
        return {"ok": False, "ollama": False}, 503


SOCIAL = re.compile(
    r"(?:hi+|hey+|hello+|hiya|namaste|good (?:morning|afternoon|evening|night)|"
    r"how (?:are you|s it going)|are you there|who are you|what can you (?:do|help with)|how can you help me|"
    r"can (?:you help me|we talk|i ask (?:you )?(?:something|a question))|"
    r"i need (?:some )?help|help|thank(?:s| you)(?: so much| a lot)?|thx|"
    r"ok(?:ay)?|got it|bye+|goodbye|see you)"
)


def is_social(message):
    # Only route whole conversational turns. A greeting may precede a policy question.
    text = " ".join(re.findall(r"\w+", message.casefold()))
    if not text:
        return message.strip().strip("👋🙏😊🙂👍🏻🏼🏽🏾🏿️ ") == ""
    text = re.sub(r"\bsar ai\b", "aura", text)
    text = text.removeprefix("aura ").removesuffix(" aura")
    text = re.sub(r"^(?:hi+|hey+|hello+)(?: aura| there)?(?: |$)", "", text)
    return not text or text == "aura" or bool(SOCIAL.fullmatch(text))


def definition_source(question):
    request_match = re.fullmatch(
        r"(?:what is|what's|define|explain|what does|full form of)\s+([a-z]{2,8})"
        r"(?:\s+(?:mean|stand for|act))?[?.! ]*", question, re.I)
    if not request_match:
        return None
    key = request_match[1].upper()
    for chunk in chunks:
        text = chunk["text"]
        # Derive short names from the subject and purpose in formal Act titles.
        for title in re.finditer(r"([A-Z][a-z]+ [A-Z][a-z]+) of [^().]{1,65} \(([A-Z][a-z]+)[^()]*\) Act, \d{4}", text):
            phrase = f"{title[2]} of {title[1]}"
            if "".join(word[0] for word in phrase.split()).upper() == key:
                return key, phrase, title[0], chunk
        for label in re.finditer(r"((?:[A-Za-z]+ ){1,8}[A-Za-z]+) \(([A-Z]{2,8})\)", text):
            if label[2] != key:
                continue
            tokens = label[1].split()
            for start, word in enumerate(tokens):
                if word[0].isupper() and "".join(t[0] for t in tokens[start:] if t[0].isupper()) == key:
                    phrase = " ".join(tokens[start:])
                    return key, phrase, f"{phrase} ({key})", chunk
    return None


@lru_cache(maxsize=1)
def manual_reader():
    return PdfReader(PDF)


@lru_cache(maxsize=256)
def manual_page(number):
    text = manual_reader().pages[number - 1].extract_text() or ""
    return re.sub(r"\s+", " ", text).strip()


@lru_cache(maxsize=1)
def clause_index():
    reader = manual_reader()
    return ClauseSearch(load_clauses(
        ROOT / "clause-index.json", PDF, reader, wanted(len(reader.pages)), manual_page, embed, EMBED
    ))


VALID_LABELS = ("policy", "complaint", "draft", "private_draft", "listen", "unclear")
ROUTE_FORMAT = {
    "type": "object",
    "properties": {
        "label": {"type": "string", "enum": list(VALID_LABELS)},
        "standalone_question": {"type": "string"},
        "has_private_details": {"type": "boolean"},
    },
    "required": ["label", "standalone_question", "has_private_details"],
}
CONSIDERATE_OPENING = (
    "I’m sorry you’re dealing with this. You can speak privately with HR "
    "or the relevant committee about your options."
)


def complete_condition(text, page):
    """Keep an adjacent qualification attached to the rule that it qualifies."""
    body = manual_page(page)
    start = body.find(text)
    if start < 0:
        return text
    end = start + len(text)
    qualifier = re.match(r" (?:Otherwise|Provided that|This applies only)\b[^.]+\.", body[end:])
    return body[start:end + qualifier.end()] if qualifier else text


def route_request(question, turns):
    """Classify the request, detect private details, and resolve pronouns using a single 7B JSON call."""
    history_lines = [
        f"Employee: {t['employee']}\nAssistant: {t['assistant']}" for t in turns[-2:]
    ]
    payload = {
        "earlier_conversation": history_lines,
        "latest_message": question,
    }
    try:
        result = ollama.chat(
            model=TEXT_MODEL,
            format=ROUTE_FORMAT,
            keep_alive="15m",
            options={"num_ctx": 4096, "num_predict": 120, "temperature": 0},
            messages=[
                {"role": "system", "content": (
                    "Classify the employee's latest_message into one label, rewrite it as a "
                    "self-contained standalone_question using earlier_conversation only to resolve "
                    "pronouns or references, and set has_private_details.\n"
                    "Labels:\n"
                    "- policy: asking about HR rules, leave, travel, benefits, pay, attendance, or procedures.\n"
                    "- complaint: reporting or asking about harassment, misconduct, unfair treatment, "
                    "grievance, retaliation, or feeling unsafe/uncomfortable at work.\n"
                    "- private_draft: asking to write/draft a message while hiding, omitting, or not sharing medical, health, or personal details/reasons.\n"
                    "- draft: asking to write, rewrite, or word a message, email, or letter when not asking to hide medical or personal details.\n"
                    "- listen: sharing feelings or a situation without asking a policy question or for a draft.\n"
                    "- unclear: too vague or incomplete to know what policy or help is needed.\n"
                    "has_private_details: true if latest_message or earlier_conversation mentions "
                    "medical, health, illness, hospitalization, or sensitive personal details; false otherwise."
                )},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
            ],
        )
        parsed = json.loads(result["message"]["content"])
        if not isinstance(parsed, dict):
            return "policy", question, True
        label = parsed.get("label")
        standalone = parsed.get("standalone_question")
        has_private = parsed.get("has_private_details")
        if not isinstance(has_private, bool):
            has_private = True
        if label not in VALID_LABELS:
            return "policy", question, True
        if not isinstance(standalone, str) or not standalone.strip():
            standalone = question
        return label, standalone.strip()[:500], has_private
    except (json.JSONDecodeError, KeyError, TypeError, AttributeError):
        return "policy", question, True


def search_policy(query_text):
    """Hybrid search across the staff manual using one uniform relevance threshold."""
    vector = embed(["search_query: " + query_text])[0]
    ranked = clause_index().rank(query_text, vector)
    passages = []
    for candidate, semantic, lex in ranked:
        if semantic < 0.64 or (lex <= 0 and semantic < 0.73):
            continue
        if candidate["text"] not in manual_page(candidate["page"]):
            continue
        excerpt = {
            "page": candidate["page"],
            "text": complete_condition(candidate["text"], candidate["page"]),
        }
        if excerpt not in passages:
            passages.append(excerpt)
        if len(passages) == 3:
            break
    return passages


def reflect_briefly(question, turns):
    """Reflect briefly on what the employee shared, without advice or policy claims."""
    result = ollama.chat(
        model=TEXT_MODEL,
        keep_alive="15m",
        options={"num_ctx": 4096, "num_predict": 100, "temperature": 0},
        messages=[
            {"role": "system", "content": (
                "Reflect briefly and empathetically on what the employee shared in 1-2 short sentences. "
                "Do not give advice, do not suggest actions, and do not make any policy claims."
            )},
            {"role": "user", "content": json.dumps({
                "earlier": [t["employee"] for t in turns[-2:]],
                "latest": question,
            }, ensure_ascii=False)},
        ],
    )
    return result["message"]["content"].strip() or "I hear you. Take your time—I’m here to listen."


def ask_clarifying_question(question, turns):
    """Ask one short clarifying question when the request is unclear."""
    result = ollama.chat(
        model=TEXT_MODEL,
        keep_alive="15m",
        options={"num_ctx": 4096, "num_predict": 80, "temperature": 0},
        messages=[
            {"role": "system", "content": (
                "Ask exactly one short, polite clarifying question to understand what the employee "
                "needs help with. Do not state any HR policy or give advice."
            )},
            {"role": "user", "content": json.dumps({
                "earlier": [t["employee"] for t in turns[-2:]],
                "latest": question,
            }, ensure_ascii=False)},
        ],
    )
    return result["message"]["content"].strip() or "Could you share a bit more about what you need help with? You can leave out names."


PRIVATE_DRAFT_TEMPLATE = (
    "Subject: [Request subject]\n\n"
    "Hello [Recipient name],\n\n"
    "I am writing to request [time off / an adjustment / a brief meeting] on [date(s) or timeframe] "
    "due to a personal matter. Please let me know if you need any further scheduling details.\n\n"
    "Thank you,\n"
    "[Your name]"
)


SUPPORT_FORMAT = {
    "type": "object",
    "properties": {"supported": {"type": "boolean"}},
    "required": ["supported"],
}


def summarize_quotes(question, passages):
    """Write one plain-language sentence answering the question from the retrieved quotes alone."""
    quotes_text = [p["text"] for p in passages]
    result = ollama.chat(
        model=TEXT_MODEL,
        keep_alive="15m",
        options={"num_ctx": 4096, "num_predict": 80, "temperature": 0},
        messages=[
            {"role": "system", "content": (
                "Write exactly one plain-language sentence that answers the question using ONLY the "
                "provided quotes. Do not add any facts, rules, or numbers not in the quotes. "
                "If the quotes do not directly answer the question, state only what the quotes say."
            )},
            {"role": "user", "content": json.dumps({
                "question": question,
                "quotes": quotes_text,
            }, ensure_ascii=False)},
        ],
    )
    return result["message"]["content"].strip()


def verify_summary(sentence, question, passages):
    """Confirm every number is in a quote and a second check verifies support and yes/no direction."""
    if not sentence:
        return False
    quotes_joined = " ".join(p["text"] for p in passages)
    quote_numbers = set(re.findall(r"\b\d+(?:\.\d+)?\b", quotes_joined))
    sentence_numbers = set(re.findall(r"\b\d+(?:\.\d+)?\b", sentence))
    if not sentence_numbers <= quote_numbers:
        return False
    try:
        result = ollama.chat(
            model=TEXT_MODEL,
            format=SUPPORT_FORMAT,
            keep_alive="15m",
            options={"num_ctx": 4096, "num_predict": 30, "temperature": 0},
            messages=[
                {"role": "system", "content": (
                    "Decide whether candidate_sentence is completely supported by quotes alone. "
                    "Check that any yes/no, allowed/not-allowed, or can/cannot direction matches the "
                    "quotes, and no extra facts or conditions are added. Return JSON {\"supported\": true} "
                    "or {\"supported\": false}."
                )},
                {"role": "user", "content": json.dumps({
                    "question": question,
                    "quotes": [p["text"] for p in passages],
                    "candidate_sentence": sentence,
                }, ensure_ascii=False)},
            ],
        )
        parsed = json.loads(result["message"]["content"])
        return isinstance(parsed, dict) and parsed.get("supported") is True
    except (json.JSONDecodeError, KeyError, TypeError, AttributeError):
        return False


def draft_message(standalone, turns):
    """Draft a message about what the user actually asked, with placeholders for missing facts."""
    result = ollama.chat(
        model=TEXT_MODEL,
        keep_alive="15m",
        options={"num_ctx": 4096, "num_predict": 180, "temperature": 0},
        messages=[
            {"role": "system", "content": (
                "Write a ready-to-send message from the employee's perspective about what they actually asked. "
                "Use placeholders in square brackets (such as [date], [amount], [recipient name]) for any missing facts. "
                "Do not repeat the prompt or explain how to write it. "
                "Do not invent policy rules, entitlements, numbers, deadlines, promises, or events."
            )},
            {"role": "user", "content": json.dumps({
                "earlier_messages": [t["employee"] for t in turns[-2:]],
                "request": standalone,
            }, ensure_ascii=False)},
        ],
    )
    return result["message"]["content"].strip() or "I couldn’t generate a draft right now. Please try again."


@app.post("/ask")
def ask():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return {"error": "Expected a JSON object."}, 400
    question = data.get("question")
    model = data.get("model")
    if not isinstance(question, str) or not question.strip() or not isinstance(model, str) or model not in MODELS:
        return {"error": "Type a question and pick a model."}, 400
    question = question.strip()[:500]

    history = data.get("history", [])
    if not isinstance(history, list):
        return {"error": "Invalid conversation."}, 400
    turns = []
    for turn in history[-HISTORY_LIMIT:]:
        if isinstance(turn, str):
            turn = {"question": turn}
        if not isinstance(turn, dict):
            return {"error": "Invalid conversation turn."}, 400
        previous = turn.get("question")
        reply = turn.get("answer", "")
        if not isinstance(previous, str) or not isinstance(reply, str):
            return {"error": "Invalid conversation text."}, 400
        if not is_social(previous):
            turns.append({"employee": previous[:500], "assistant": reply[:700]})

    def generate():
        with lock:
            try:
                yield json.dumps({"status": "understanding"}) + "\n"
                if is_social(question):
                    thanks = re.match(r"^(?:thanks|thank you|thx)\b", question, re.I)
                    yield json.dumps({"token": (
                        "You’re welcome." if thanks else
                        "Hi, I’m AURA. I can help you find IIMA staff policies or prepare a message to HR."
                    )}) + "\n"
                    return
                definition = definition_source(question)
                if definition:
                    key, phrase, title, chunk = definition
                    source = {"page": chunk["page"], "text": title}
                    yield json.dumps(verified_answer(f"{key} — {phrase}", [1], [source])) + "\n"
                    return

                label, standalone, has_private_details = route_request(question, turns)
                yield json.dumps({"status": "reviewing", "sensitive": label == "complaint"}) + "\n"

                if label == "private_draft" or (label == "draft" and has_private_details):
                    yield json.dumps({"token": PRIVATE_DRAFT_TEMPLATE}) + "\n"
                    return

                if label == "draft":
                    yield json.dumps({"status": "preparing"}) + "\n"
                    yield json.dumps({"token": draft_message(standalone, turns)}) + "\n"
                    return

                if label == "listen":
                    yield json.dumps({"status": "preparing"}) + "\n"
                    yield json.dumps({"token": reflect_briefly(question, turns)}) + "\n"
                    return

                if label == "unclear":
                    yield json.dumps({"status": "preparing"}) + "\n"
                    yield json.dumps({"token": ask_clarifying_question(question, turns)}) + "\n"
                    return

                passages = search_policy(standalone)
                if label == "complaint":
                    if passages:
                        quotes = "\n\n".join(f"> {item['text']}" for item in passages)
                        answer = CONSIDERATE_OPENING + "\n\nRelevant clauses from the staff manual\n\n" + quotes
                        reply = verified_answer(answer, range(1, len(passages) + 1), passages)
                    else:
                        reply = {"token": CONSIDERATE_OPENING}
                    yield json.dumps(reply) + "\n"
                    return

                # Default: policy
                if passages:
                    yield json.dumps({"status": "preparing"}) + "\n"
                    quotes = "\n\n".join(f"> {item['text']}" for item in passages)
                    summary = summarize_quotes(standalone, passages)
                    if verify_summary(summary, standalone, passages):
                        answer = f"{summary}\n\nRelevant clauses from the staff manual\n\n{quotes}"
                    else:
                        answer = f"Relevant clauses from the staff manual\n\n{quotes}"
                    reply = verified_answer(answer, range(1, len(passages) + 1), passages)
                else:
                    reply = {"token": (
                        "I couldn’t confirm a policy answer to your question. "
                        "Ask HR to confirm how the manual applies to your situation."
                    )}
                yield json.dumps(reply) + "\n"
            except ConnectionError:
                yield json.dumps({"error": "Cannot reach local Ollama. Start Ollama and retry."}) + "\n"
            except Exception as exc:
                app.logger.warning("Answer failed (%s)", type(exc).__name__)
                yield json.dumps({"error": "I couldn’t complete the answer. Your conversation is still here. Please try again."}) + "\n"

    return Response(generate(), mimetype="application/x-ndjson")


@app.get("/manual")
def manual():
    response = send_file(PDF, mimetype="application/pdf")
    response.cache_control.no_store = True
    return response


if __name__ == "__main__":
    if not PASSWORD:
        sys.exit("Set HR_PASSWORD first (see README).")
    try:
        chunks = load_index()
    except (ConnectionError, ollama.ResponseError) as exc:
        sys.exit(f"Could not build the index with {EMBED}: {exc}. See Ollama setup in README.md.")
    app.run(host="127.0.0.1", port=5000, debug=False, threaded=True)
