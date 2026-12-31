# SAR.AI

## Plan
Goal: a private HR question-and-answer web app over the IIMA staff manual.

Flask builds a local clause index with `nomic-embed-text`. The index retains page numbers and detected chapter and section headings. Retrieval combines keyword and embedding rankings across the current question and recent conversation. Multi-part questions search each part separately. Policy lookup displays exact PDF-checked excerpts when relevance checks pass. Greetings and simple definitions use separate paths.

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
py -m venv venv
.\venv\Scripts\python -m pip install -r requirements.txt
$env:HR_PASSWORD = Read-Host "Choose a long local password"
.\venv\Scripts\python app.py
```

Open http://127.0.0.1:5000 and sign in with any username and the password you chose. Required Ollama models: `nomic-embed-text` (for embeddings) and `qwen2.5:7b` (for routing and text). If Ollama does not respond, run `ollama serve` in a separate PowerShell window.
The app finds the included `HR Policy Manual 2026_20.03.26.pdf` automatically and falls back to `manual.pdf`. To use another authorized PDF, set `$env:HR_MANUAL_PATH` to its absolute path before starting the app. The first run builds the index and may take a while. Indexes from earlier versions rebuild automatically.

Policy lookup displays verbatim excerpts checked against the active PDF. Unsupported or weakly matched questions receive a referral to HR. For communication requests, a local model can draft wording from the conversation. The app screens for policy claims, promises of action, and medical details when the employee asks to omit them. The local clause index is built on the first policy request and rebuilt when the manual changes.

For questions that identify a specific procedure, retrieval searches within that manual section. Follow-ups can inherit the active subject, and an explicit switch to another procedure takes precedence. This keeps complaint filing separate from inquiry timing and domestic duty travel separate from Leave Travel Concession. The section rules guide search; the displayed wording comes from the PDF.

## Conversation benchmark

With Ollama running, run `.\venv\Scripts\python benchmark.py 0`. Append scenario numbers to run a subset. The benchmark sends all three messages per scenario with their conversation context. It records the target page, cited pages, elapsed time, source integrity and disposition. Target 0 marks clarification cases and -1 marks unsupported requests. A matching citation measures retrieval, while answer correctness needs separate review. Set `AURA_BENCHMARK_OUTPUT` to a fresh local file to save the scorecard.

For content review, set `SAR_REVIEW_OUTPUT` to a fresh private file before running the benchmark. It contains raw replies, including manual text. Keep it local and delete it after grading. The local Phase 1 scorecard records each expected answer, its PDF page and clause when applicable, and the reviewer’s result. A complete, unambiguous excerpt can score correct. An incomplete reply that withholds a decision is declined. A misleading excerpt, wrong rule, or response that performs the wrong task scores wrong. For requests the manual does not cover, acknowledging the gap and giving a suitable next step can score correct. Grade each new run against the expectations.

The current tab sends up to four recent exchanges for follow-ups, including the first 700 characters of each reply. Select New conversation to clear the visible thread and its context. Drafts stay in the conversation until cleared or refreshed.

## Care
The manual is marked confidential and for restricted circulation. Keep the manual and generated index local. The shared password is intended for local testing. Obtain HR approval and use an approved internal access method before giving other staff access.
