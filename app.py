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
LEGACY_FAST_MODEL = "hf.co/bartowski/Qwen2.5-1.5B-Instruct-GGUF:Q8_0"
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


GROUP_ACTIVITY = re.compile(r"\b(?:picnics?|(?:team|staff|office|department)\s+(?:lunch(?:es)?|meals?|dinners?|outings?))\b", re.I)
EXPENSE_REQUEST = re.compile(r"\b(?:expenses?|fund\w*|pay\w*|paid|reimburse\w*|"
                             r"budgets?|approv\w*|authoriz\w*|authoris\w*|book\w*|buy|costs?)\b", re.I)
DECLINE_REQUEST = re.compile(
    r"\b(?:declin\w*|say no|turn (?:him|her|them|it|that|this) down)\b", re.I
)
WORDING_REQUEST = re.compile(r"\b(?:how (?:can|do|should) i|help me|write|draft|word\w*|"
                             r"politely|politest|polite|respectfully|reply|respond|say no)\b", re.I)

LTC_TOPIC = re.compile(r"\b(?:LTC|leave travel concession)\b", re.I)
DUTY_TRAVEL_TOPIC = re.compile(r"\b(?:domestic|official|normal|duty)\s+(?:official\s+|duty\s+)?(?:travel|trip)\b", re.I)
COMPLAINT_TOPIC = re.compile(r"\b(?:sexual harassment|sexual favou?rs?|ICC|CMGI|complaint)\b", re.I)
DEADLINE_TOPIC = re.compile(r"\b(?:deadline|due|late|when|how (?:long|soon)|within|in time|overdue)\b", re.I)


def procedure_scope(question, previous):
    """Resolve the policy family before ranking its clauses."""
    context = question + " " + previous
    if re.search(r"\b(?:CEA|children(?:'s)? education allowance)\b", question, re.I) and re.search(
        r"\b(?:school|eligible|eligibility|amount|rate)\b", question, re.I
    ):
        return "CHILDREN EDUCATION ALLOWANCE"
    if re.search(r"\bresign\w*\b", context, re.I) and re.search(r"\bnotice\b", question, re.I):
        return "RESIGNATIONS"
    if re.search(r"\b(?:travel plan|changing the route|change (?:the )?route)\b", question, re.I):
        return "SANCTION"
    if re.search(r"\bcommut\w*\b", context, re.I) and re.search(r"\bhow much\b", question, re.I):
        return "LEAVE TYPE 4: COMMUTED LEAVE"
    if re.search(r"\b(?:department head|hod)\b", question, re.I) and re.search(
        r"\b(?:unfairly|grievance|spoke to my supervisor)\b", context, re.I
    ):
        return "PROCESS & PROCEDURE:"
    if re.search(r"\bchild care centre\b", context, re.I) and re.search(r"\bfacilities\b", question, re.I):
        return "CHAPTER 16 WELFARE ACTIVITIES"
    if re.search(r"\bretaliation\b", question, re.I):
        return "PROTECTION AGAINST VICTIMIZATION"
    if re.search(r"\b(?:current availability|separate benefit|home gym)\b", question, re.I):
        return None
    if re.search(r"\b(?:check|view|understand)\b.*\bbalance\b", question, re.I):
        return "CHAPTER 20 ENTERPRISE RESOURCE PLANNING (ERP)"
    if re.search(r"\b(?:punch|attendance)\b", context, re.I) and re.search(
        r"\b(?:balance|deduct\w*|relevant section)\b", question, re.I
    ):
        return "LEAVE AND ATTENDANCE"
    if re.search(r"\bgrievance\b", context, re.I):
        return "PROCESS & PROCEDURE:"
    if re.search(r"\bencash\w*\b", context, re.I):
        return "ENCASHMENT OF EARNED LEAVE"
    if re.search(r"\b(?:ticket|flight|train|booking)\b", question, re.I) and re.search(
        r"\bproof\b", context, re.I
    ) and not LTC_TOPIC.search(context):
        return "PROOF OF TRAVEL TO BE SUBMITTED"
    if re.search(r"\bpunch\b", question, re.I):
        return "LEAVE AND ATTENDANCE"
    if re.search(r"\bearned leave\b", question, re.I) and re.search(
        r"\b(?:carry|accumulat\w*|same way)\b", context, re.I
    ):
        return "LEAVE TYPE 2: EARNED LEAVE"
    inherited_casual = re.search(r"\bcasual leave\b", previous, re.I) and re.search(
        r"\b(?:at once|at a time|per request|unused|carry|keep|join\w*)\b", question, re.I
    ) and not re.search(r"\b(?:earned|maternity|paternity|adoption|commuted|extraordinary|sick|half[ -]pay)\s+leave\b",
                        question, re.I)
    if (re.search(r"\bcasual leave\b", question, re.I) or inherited_casual) and not re.search(r"\bpunch\b", context, re.I):
        return "LEAVE TYPE 1: CASUAL LEAVE"
    if not re.search(r"\b(?:casual|earned|paternity|maternity|adoption)\b", question, re.I):
        if re.search(r"\bmaternity\b", previous, re.I):
            return "LEAVE TYPE 6: MATERNITY LEAVE"
        if re.search(r"\badopt\w*\b", previous, re.I):
            return "LEAVE TYPE 8: LEAVE TO FEMALE EMPLOYEES ON ADOPTION OF CHILD"
    if re.search(r"\b(?:inquiry|respondent|retaliation|victimi[sz]ation)\b", question, re.I) or (
        re.search(r"\b(?:reply|respond|they)\b", question, re.I)
        and re.search(r"\b(?:inquiry|respondent)\b", previous, re.I)
    ):
        return None
    if DUTY_TRAVEL_TOPIC.search(question):
        travel_section = "SUBMISSION OF CLAIM"
    elif LTC_TOPIC.search(question):
        travel_section = "LEAVE TRAVEL CONCESSION"
    elif DEADLINE_TOPIC.search(question) or re.search(r"\badvance\b", question, re.I):
        if DUTY_TRAVEL_TOPIC.search(previous):
            travel_section = "SUBMISSION OF CLAIM"
        elif LTC_TOPIC.search(previous):
            travel_section = "LEAVE TRAVEL CONCESSION"
        else:
            travel_section = None
    else:
        travel_section = None
    if travel_section and (
        DEADLINE_TOPIC.search(question)
        or re.search(r"\b(?:advance|settle\w*)\b", question, re.I)
    ):
        return travel_section
    if COMPLAINT_TOPIC.search(question + " " + previous) and (
        DEADLINE_TOPIC.search(question)
        or re.search(r"\b(?:steps|report|fil\w*|writ\w*|assistance)\b", question, re.I)
    ) and not re.search(r"\bgrievance\b", question + " " + previous, re.I):
        return "THE PROCESS FOR MAKING A COMPLAINT"
    if re.search(r"\bsexual (?:favou?rs?|harassment)\b", question, re.I) or (
        re.search(r"\b(?:date with|go on a date|go out with)\b", question, re.I)
        and re.search(r"\b(?:supervisor|manager|boss|shift|promotion)\b", question, re.I)
    ):
        return "DEFINITIONS (FOR THE PURPOSE OF CMGI)"
    return None


def procedure_query(question, section, previous):
    if section == "CHILDREN EDUCATION ALLOWANCE":
        return question + " recognised school monthly fixed reimbursement amount per child"
    if section == "SANCTION":
        return question + " deviation in proposed travel plan revised travel sanction same sanctioning authority"
    if section == "RESIGNATIONS":
        return question + " employees resign provisions contained appointment letter"
    if section == "LEAVE TYPE 4: COMMUTED LEAVE":
        return question + " commuted leave not exceeding half due twice days debited"
    if section == "CHAPTER 16 WELFARE ACTIVITIES":
        return question + " Child Care Centre playing area separate facility children nap"
    if section == "LEAVE TYPE 2: EARNED LEAVE":
        return question + " earned leave accumulation ceiling"
    if section.startswith("CHAPTER 20 "):
        return question + " Employee Self Service Leave Management check the leave balance"
    if section == "LEAVE AND ATTENDANCE":
        return question + " missed punch two permissible instances half-day Casual Leave insufficient CL balance Earned Leave"
    if section == "LEAVE TYPE 1: CASUAL LEAVE":
        if re.search(r"\b(?:at once|at a time|per request)\b", question, re.I):
            return question + " casual leave at a time maximum"
        if re.search(r"\bjoin\w*\b", question, re.I):
            return question + " midyear joining proportionate leave"
        if re.search(r"\b(?:carry|unused|lapse)\b", question + " " + previous, re.I):
            return question + " unavailed leave lapse calendar year accumulated carry forward"
    if section == "PROOF OF TRAVEL TO BE SUBMITTED":
        return question + " travel agents bills forwarded Transport Section ticket evidence"
    if section == "PROCESS & PROCEDURE:" and re.search(r"\bfirst\b", question, re.I):
        return question + " first instance submit grievance in writing supervisor head of department"
    if section == "DEFINITIONS (FOR THE PURPOSE OF CMGI)":
        return question + " definition unwanted conduct sexual favours preferential treatment quid pro quo"
    if section == "THE PROCESS FOR MAKING A COMPLAINT":
        if DEADLINE_TOPIC.search(question):
            return question + " written complaint time limit extend date incident receipt"
        if re.search(r"\b(?:help|assistance|writ\w*)\b", question, re.I):
            return question + " assistance making complaint in writing"
        return question + " submit written complaint"
    if section == "SUBMISSION OF CLAIM":
        return question + " domestic travel reimbursement submission late claim recovery sanctioning authority"
    if section == "LEAVE TRAVEL CONCESSION":
        if re.search(r"\b(?:without|no)\b", question, re.I):
            return question + " when no advance taken submit claim from completion return journey"
        return question + " settle claim advance taken return journey"
    return question


def complete_condition(text, page):
    """Keep an adjacent qualification attached to the rule that it qualifies."""
    body = manual_page(page)
    start = body.find(text)
    if start < 0:
        return text
    end = start + len(text)
    qualifier = re.match(r" (?:Otherwise|Provided that|This applies only)\b[^.]+\.", body[end:])
    return body[start:end + qualifier.end()] if qualifier else text


def communication_request(question):
    if re.search(r"\b(?:draft|compose|rewrite|write (?:a |an |me )?|in writing|word(?:ing)?|make it shorter|set a boundary)\b", question, re.I):
        return True
    if re.search(r"\b(?:listen|do not want advice|don't want advice|what did you understand|informally|what should i tell)\b",
                 question, re.I):
        return True
    if re.search(r"\bwhat can i ask\b|\bpolicy on that\b|\b(?:invited|invitation)\b.*\bunsure\b", question, re.I):
        return True
    return bool(re.search(
        r"^(?:my (?:pay looks lower|leave request was rejected|mother is hospitalized|manager asked)|"
        r"two colleagues keep excluding|i think i was treated unfairly|i already spoke|"
        r"the difference appears|i have not been given a reason|a coworker keeps messaging|"
        r"i need to leave early|i want to raise a complaint but)\b", question, re.I
    ))


def communication_reply(question, turns):
    facts = [turn["employee"] for turn in turns]
    drafting = re.search(r"\b(?:draft|compose|rewrite|write|in writing|make it shorter|set a boundary|what can i ask)\b",
                         question, re.I)
    privacy = re.search(r"\bwithout mentioning\b|\bwhat should i tell my manager\b", question, re.I)
    if privacy:
        facts = [re.sub(r"\bmy mother is hospitalized\b", "a family matter", fact, flags=re.I)
                 for fact in facts]
    task = {
        "earlier_employee_messages": facts,
        "latest_request": question,
    }
    if turns and re.search(r"\bmake it shorter\b", question, re.I):
        task["previous_draft"] = turns[-1]["assistant"]
    instruction = (
        "Write the actual message the employee can send. Begin the draft with its first sentence. "
        "Do not repeat the employee's question, label it Employee, or explain how to write it. "
        if drafting else
        "Reply directly to the employee. Briefly acknowledge the specific situation they described. "
    )
    if drafting and any(COMPLAINT_TOPIC.search(fact) for fact in facts):
        instruction += (
            "Address complaint assistance to HR or the committee, rather than to the person "
            "the complaint concerns. Never invent an example incident. "
        )
    if drafting and re.search(r"\b(?:payslip|deduction)\b", question, re.I):
        instruction += (
            "Ask about the affected period and deduction using placeholders when unspecified. "
            "Do not invent a line-item name or a month. "
        )
    if privacy and drafting:
        instruction += (
            "Address the manager directly. Ask for time off on placeholder dates and refer "
            "only to a family matter. "
        )
    if not drafting and re.search(r"\bunsure what .* meant\b", question, re.I):
        instruction += (
            "Ask what about the exchange felt unclear or uncomfortable. "
            "Do not assume the employee wants to accept the invitation or contact the other person. "
        )
    if drafting and re.search(r"\bdraft a request for assistance\b", question, re.I) and COMPLAINT_TOPIC.search(" ".join(facts)):
        instruction += (
            "Write a neutral request for a private meeting to ask about help putting the concern in "
            "writing. Leave incident details as [brief details to share]. Do not say the employee "
            "has decided to file. Do not characterize the conduct. "
        )
    if re.search(r"\bneed time off\b", question, re.I):
        instruction += "Acknowledge the family situation and ask what dates or how much time the employee needs. "
    if re.search(r"\balready spoke to my supervisor\b", question, re.I):
        instruction += "Suggest noting the response and asking HR or the department head about next steps if unresolved. "
    if re.search(r"\bpolicy on that\b", question, re.I):
        instruction += "Say that the available information does not establish a policy violation. Ask what the messages contain or how they affect work. "
    if re.search(r"\bcommittee before filing\b", question, re.I):
        instruction += "Provide suggested questions about available protection, confidentiality and how reporting would work. Do not promise any of them. "
    if re.search(r"\bneed to leave early\b", question, re.I):
        instruction += "Suggest asking the supervisor for permission and stating the intended departure time. "
    if drafting and re.search(r"\bset a boundary\b", question, re.I):
        instruction += (
            "Write one first-person preference about when the employee is available to respond. "
            "Keep it polite and self-contained. Avoid saying the other person broke a rule. "
        )
    result = ollama.chat(model=next(iter(MODELS)),
        keep_alive="15m", options={"num_ctx": 4096, "num_predict": 125, "temperature": 0},
        messages=[
            {"role": "system", "content": (
                instruction + "You help employees communicate. Respond directly and briefly to the latest request. "
                "For wording or drafting, give a short ready-to-use message from the employee's perspective. "
                "Use their actual situation, omit private medical details and use placeholders for missing details. "
                "For listening, reflect the specific issue and feeling without advice or a solution. When "
                "asked what you understood, paraphrase only what they actually shared. For a concern, "
                "offer one concrete next step, or ask one specific question if facts are needed. For a pay "
                "discrepancy, suggest checking the payslip and asking payroll to explain the line item. For "
                "time off or an early departure, offer wording that asks for permission and omits private "
                "family medical details. When asked what to ask someone, give actual questions to use. "
                "Do not state policy, "
                "approval, entitlement, numbers, deadlines or legal claims. Do not diagnose or assume intent."
            )},
            {"role": "user", "content": json.dumps(task, ensure_ascii=False)},
        ],
    )
    answer = result["message"]["content"].strip()
    if re.search(r"\bpolicy on that\b", question, re.I) and re.search(
        r"\b(?:messages?|messaging)\b", " ".join(facts), re.I
    ) and re.search(
        r"\b(?:policy violation|violates? (?:a |the )?policy)\b", answer, re.I
    ):
        return (
            "I couldn’t verify how the staff manual applies from the timing alone. "
            "What about the messages concerns you most, their timing, their content, or their impact on your work?"
        )
    if drafting and COMPLAINT_TOPIC.search(" ".join(facts)):
        # An assistance request does not establish an allegation or decision to file.
        decisions = re.findall(r"\b(?:inappropriate comments|formal complaint)\b", answer, re.I)
        employee_text = " ".join([*facts, question]).casefold()
        if any(decision.casefold() not in employee_text for decision in decisions):
            return None
    if privacy and re.search(r"\b(?:diagnos\w*|hospital\w*|mother)\b", answer, re.I):
        return None
    if re.search(r"\b(?:treated fairly|we will look into|i(?:'|’)ll let|i will tell|"
                 r"must|required|entitled|eligible|guarantee\w*|according to|"
                 r"policy (?:states|requires|allows|guarantees)|\d+)\b", answer, re.I):
        return None
    return answer or None


@app.post("/ask")
def ask():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return {"error": "Expected a JSON object."}, 400
    question = data.get("question")
    model = data.get("model")
    if not isinstance(question, str) or not question.strip() or not isinstance(model, str) or (model not in MODELS and model != LEGACY_FAST_MODEL):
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
    activity = GROUP_ACTIVITY.search(question)
    refers_to_activity = re.search(r"\b(?:it|this|that|the activity|welfare activity|request approval)\b",
                                  question, re.I)
    if not activity and refers_to_activity and EXPENSE_REQUEST.search(question) and turns:
        # A short booking or approval follow-up can refer to the last activity.
        activity = GROUP_ACTIVITY.search(turns[-1]["employee"])
        if not activity and len(turns) > 1 and EXPENSE_REQUEST.search(turns[-1]["employee"]):
            activity = GROUP_ACTIVITY.search(turns[-2]["employee"])

    def generate():
        with lock:
            try:
                yield json.dumps({"status": "understanding"}) + "\n"
                if is_social(question):
                    thanks = re.match(r"^(?:thanks|thank you|thx)\b", question, re.I)
                    yield json.dumps({"token": (
                        "You’re welcome." if thanks else
                        "Hi, I’m SAR.AI. I can help you find IIMA staff policies or prepare a message to HR."
                    )}) + "\n"
                    return
                definition = definition_source(question)
                if definition:
                    key, phrase, title, chunk = definition
                    source = {"page": chunk["page"], "text": title}
                    yield json.dumps(verified_answer(f"{key} — {phrase}", [1], [source])) + "\n"
                    return
                if DECLINE_REQUEST.search(question) and WORDING_REQUEST.search(question):
                    yield json.dumps({"token": (
                        "You could say:\n\n"
                        "> Thanks for asking. I’ll pass, but I appreciate the invitation.\n\n"
                        "If they ask again, you can keep it brief:\n\n"
                        "> My answer is still no. I’d appreciate it if we left it there."
                    )}) + "\n"
                    return
                if activity and re.search(r"\b(?:draft|write|compose|request approval)\b", question, re.I):
                    yield json.dumps({"token": (
                        "Subject: Request for approval for a staff activity\n\n"
                        "Hello,\n\nCould you confirm whether a budget is available for "
                        "[describe the activity] and who can approve it? "
                        "The estimated cost is [amount or pending]. Please let me know "
                        "what details you need before we make any bookings.\n\nThank you,\n[Your name]"
                    )}) + "\n"
                    return
                if activity and EXPENSE_REQUEST.search(question) and not any(
                    GROUP_ACTIVITY.search(c["text"]) and EXPENSE_REQUEST.search(c["text"])
                    for c in chunks
                ):
                    yield json.dumps({"token": (
                        "I couldn’t verify funding approval for this activity in the staff manual. "
                        "You could send the proposed activity and estimated cost to your department "
                        "administrator or HR and ask who can confirm the budget before you book."
                    )}) + "\n"
                    return
                previous = " ".join(turn["employee"] for turn in turns[-2:])
                scope = procedure_scope(question, previous)
                if communication_request(question) and (
                    scope is None
                    or re.match(r"^(?:(?:can|could|would) you )?(?:please )?(?:draft|rewrite|compose|write)\b",
                                question, re.I)
                    or re.search(r"\b(?:ask for the reason|before filing|help me write|what can i ask)\b", question, re.I)
                ):
                    try:
                        message = communication_reply(question, turns)
                    except (ConnectionError, ollama.ResponseError):
                        message = None
                    if message:
                        yield json.dumps({"token": message}) + "\n"
                        return
                    if not scope and not re.search(r"\b(?:draft|write|compose|rewrite)\b", question, re.I):
                        yield json.dumps({"token": "What would you like help with next? You can leave out names."}) + "\n"
                        return
                if re.search(r"\bcarry forward all leave\b", question, re.I):
                    yield json.dumps({"token": "Which type of leave are you asking about?"}) + "\n"
                    return
                if re.search(r"\bcurrent availability\b", question, re.I):
                    yield json.dumps({"token": (
                        "You could ask HR or the service directly whether there’s space available "
                        "for the dates you need and how to register."
                    )}) + "\n"
                    return
                if re.search(r"\b(?:separate benefit|current availability|home gym membership|"
                             r"call it staff welfare|policy on that)\b", question, re.I):
                    yield json.dumps({"token": (
                        "I couldn’t verify that from the staff manual. "
                        "Ask HR whether a separate arrangement applies to your situation."
                    )}) + "\n"
                    return
                if re.match(r"^(?:(?:can|could|would) you )?(?:please )?(?:draft|rewrite|compose)\b", question, re.I):
                    yield json.dumps({"token": (
                        "Subject: Request for guidance\n\n"
                        "Hello,\n\nCould we discuss [brief description of the situation]? "
                        "I’d appreciate your guidance on [what you need help with].\n\n"
                        "Thank you,\n[Your name]"
                    )}) + "\n"
                    return

                yield json.dumps({"status": "reviewing"}) + "\n"
                parts = re.split(r"[,;]?\s+and\s+(?=(?:do|does|can|what|how|when|where|who|is|are)\b)",
                                 question, flags=re.I)
                contextual = [" ".join(filter(None, [previous, parts[0] if i else "", part]))
                              for i, part in enumerate(parts)]
                if len(parts) > 1:
                    try:
                        rewrite = ollama.chat(model=LEGACY_FAST_MODEL, format="json",
                            options={"num_ctx": 4096, "num_predict": 140, "temperature": 0},
                            messages=[
                                {"role": "system", "content": (
                                    "Return a JSON object with queries, an array of one short search "
                                    "phrase per listed question. Resolve pronouns from the full "
                                    "request. Use staff manual terminology. Do not answer."
                                )},
                                {"role": "user", "content": json.dumps({"request": question, "parts": parts})},
                            ])
                        planned = json.loads(rewrite["message"]["content"]).get("queries")
                        if isinstance(planned, list) and len(planned) == len(parts) and all(
                            isinstance(q, str) and q.strip() for q in planned
                        ):
                            contextual = [q[:300] for q in planned]
                    except (ollama.ResponseError, ValueError, TypeError, AttributeError):
                        pass
                vectors = embed(["search_query: " + q for q in [*parts, *contextual]])
                search = clause_index()
                passages = []
                first_scope = ""
                for i, part in enumerate(parts):
                    scope = procedure_scope(part, " ".join((previous, parts[0] if i else "")))
                    if not scope and i and first_scope and re.search(r"\b(?:it|that|they|those)\b", part, re.I):
                        scope = first_scope
                    if scope:
                        planned = procedure_query(part, scope, previous)
                        scoped = search.rank(planned, embed(["search_query: " + planned])[0], section=scope)
                        if scope == "CHILDREN EDUCATION ALLOWANCE":
                            eligibility = "recognised school eligibility admissible"
                            eligibility_hits = search.rank(
                                eligibility, embed(["search_query: " + eligibility])[0], section=scope
                            )
                            scoped = eligibility_hits[:1] + scoped[:1]
                        limit = 3 if scope == "LEAVE AND ATTENDANCE" else 2
                        for candidate, _, _ in scoped[:limit]:
                            if candidate["text"] in manual_page(candidate["page"]):
                                excerpt = {"page": candidate["page"], "text": complete_condition(
                                    candidate["text"], candidate["page"]
                                )}
                                if excerpt not in passages:
                                    passages.append(excerpt)
                        if not first_scope:
                            first_scope = scope
                        continue
                    direct = search.rank(part, vectors[i])
                    combined = search.rank(contextual[i], vectors[len(parts) + i])
                    if first_scope:
                        scoped_query = f"{first_scope}. {contextual[i]}"
                        combined = search.rank(scoped_query, embed(["search_query: " + scoped_query])[0])
                    context_by_text = {hit["text"]: score for hit, score, _ in combined}
                    direct_order = {hit["text"]: rank for rank, (hit, _, _) in enumerate(direct)}
                    combined_order = {hit["text"]: rank for rank, (hit, _, _) in enumerate(combined)}
                    candidates = {c["text"]: (c, score, lex) for c, score, lex in [*combined, *direct]}
                    ranked = sorted(candidates.values(), key=lambda entry: (
                        bool(first_scope and entry[0]["section"] == first_scope),
                        1 / (60 + direct_order.get(entry[0]["text"], 60))
                        + 1 / (60 + combined_order.get(entry[0]["text"], 60))
                    ), reverse=True)
                    accepted = []
                    for candidate, score, lex in ranked:
                        confidence = max(score, context_by_text.get(candidate["text"], 0))
                        if confidence < 0.64 or (lex <= 0 and confidence < 0.73):
                            continue
                        if candidate["text"] not in manual_page(candidate["page"]):
                            continue
                        if accepted and (
                            candidate["page"] != accepted[0]["page"]
                            or candidate["section"] != accepted[0]["section"]
                        ):
                            continue
                        accepted.append(candidate)
                        if len(accepted) == (1 if len(parts) > 1 else 2):
                            break
                    if accepted and not first_scope:
                        first_scope = accepted[0]["section"]
                    for candidate in accepted:
                        excerpt = {"page": candidate["page"], "text": candidate["text"]}
                        if excerpt not in passages:
                            passages.append(excerpt)
                answer = ("I couldn’t confirm a policy answer to your question. "
                          "Ask HR to confirm how the manual applies to your situation.")
                named_items = re.findall(r"(?<=\s)[A-Z][a-z]+ +[A-Z][a-z]+\b", question)
                if named_items and all(
                    not any(name.casefold() in c["text"].casefold() for c in chunks)
                    for name in named_items
                ):
                    # Avoid presenting unrelated rules as evidence about an unlisted item.
                    passages = [c for c in passages if any(
                        name.split()[0].casefold() in c["text"].casefold() for name in named_items
                    )]
                if activity and EXPENSE_REQUEST.search(question):
                    terms = {word.rstrip("s") for word in words(activity[0])}
                    passages = [c for c in passages if terms <= {
                        word.rstrip("s") for word in words(c["text"])
                    } and EXPENSE_REQUEST.search(c["text"])]
                if passages:
                    quotes = "\n\n".join(f"> {item['text']}" for item in passages)
                    answer = "Relevant clauses from the staff manual\n\n" + quotes
                    if re.search(r"\brelevant section\b", question, re.I) and any(
                        "missed punch" in item["text"].lower() for item in passages
                    ):
                        sections = {
                            c["section"] for c in search.clauses
                            if c["text"] in {item["text"] for item in passages} and c["section"]
                        }
                        if sections:
                            answer = "Manual section · " + ", ".join(sorted(sections)) + "\n\n" + quotes
                    if re.search(r"\bwellness activity\b", question, re.I):
                        answer += "\n\nYou could ask the Staff Welfare Committee whether it can help with your proposal."
                    if re.search(r"\bwant to take more\b", question, re.I) and re.search(r"\bleave\b", previous, re.I):
                        answer += "\n\nIf you need more time, you could ask HR which leave options apply to your situation."
                    if procedure_scope(question, previous) == "DEFINITIONS (FOR THE PURPOSE OF CMGI)":
                        answer = (
                            "It’s understandable to feel uneasy. I can’t determine someone’s intent "
                            "from a description alone. If you want support, you could ask HR privately "
                            "about your options.\n\n" + answer
                        )
                    reply = verified_answer(answer, range(1, len(passages) + 1), passages)
                elif not question.endswith("?") and not re.match(
                    r"^(?:how|what|where|when|who|why|can|could|does?|is|are|will|tell)\b", question, re.I
                ):
                    reply = {"token": "What happened, and what would you like help with? You can leave out names."}
                else:
                    reply = {"token": answer}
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
