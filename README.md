# HR policy desk

## Plan
Goal: a private HR question-and-answer web app over the IIMA staff manual.

Flask indexes the manual with local `nomic-embed-text` embeddings using passages of up to 900 characters with 150 characters of overlap. Qwen plans searches from the employee's latest message and recent conversation. The backend ranks relevant clauses, answers explicit multi-part questions separately, and reviews cited policy replies against the retrieved evidence. Greetings and simple definitions bypass policy planning.

1. Setup and run locally (this code).
2. Test 20 questions whose answers you have checked in the PDF. Note wrong page or wrong answer.
3. Tune: set PAGES in app.py to the useful chapters (conduct, gender issues, leave, grievance, resignation). This removes forms and pay tables.
4. Test privately with an authorized HR reviewer.
5. Later: several documents and letter drafting.

Done when at least 18 of 20 test answers are right and cite the right page.

## Setup (Windows PowerShell)
Run these commands from the project folder. Start the Ollama desktop app first.

```powershell
ollama pull nomic-embed-text
ollama pull qwen2.5:7b
ollama pull hf.co/bartowski/Qwen2.5-1.5B-Instruct-GGUF:Q8_0
py -m venv venv
.\venv\Scripts\python -m pip install -r requirements.txt
$env:HR_PASSWORD = Read-Host "Choose a long local password"
.\venv\Scripts\python app.py
```

Open http://127.0.0.1:5000 and sign in with any username and the password you chose. Each answer model requires its own download. If Ollama does not respond, run `ollama serve` in a separate PowerShell window.
The app finds the included `HR Policy Manual 2026_20.03.26.pdf` automatically and falls back to `manual.pdf`. To use another authorized PDF, set `$env:HR_MANUAL_PATH` to its absolute path before starting the app. The first run builds the index and may take a while. Indexes from earlier versions rebuild automatically.

Policy answers cite PDF viewer pages. The app matches generated wording against retrieved passages. Expand each source to check whether it supports the answer. Clarifications and drafts can appear without citations.

## Conversation benchmark

With Ollama running, run `.\venv\Scripts\python benchmark.py 1` for Fast or `.\venv\Scripts\python benchmark.py 0` for Accurate. Append scenario numbers to run a subset. Each scenario sends the first reply with the follow-up. Output shows scenario, target page, cited pages, elapsed seconds and answer. Target 0 calls for clarification and -1 calls for an unsupported response. Review the actual words against the manual before scoring.

The current tab sends up to four recent exchanges for follow-ups, including the first 700 characters of each reply. Select New conversation to clear the visible thread and its context. Drafts stay in the conversation until cleared or refreshed.

## Care
The manual is marked confidential and for restricted circulation. Keep the manual and generated index local. The shared password is intended for local testing. Obtain HR approval and use an approved internal access method before giving other staff access.
