"""Live local benchmark with a source-integrity check and redacted output."""
import json
import os
import time
import sys
import app
from pathlib import Path

CASES = [
    ("A colleague asked me for a favour.", 0, "He invited me to come over and chill. I'm unsure what he meant.", 0),
    ("His tone made me think he wanted a sexual favour. What does the manual say?", 48, "Tell me the steps to report this.", 51),
    ("My supervisor says I can get a better shift if I go on a date with him. What can I do?", 48, "What if I need help writing the complaint?", 51),
    ("I joined in July. Do I get the full casual leave allowance?", 69, "Can I keep the unused days for next January?", 69),
    ("I need a week off. How many casual leave days can I take at once?", 69, "Do Sundays in the middle count?", 69),
    ("I am administrative staff. How much earned leave is credited annually?", 69, "How far ahead should I apply on ESS?", 70),
    ("I have saved up earned leave. What is the accumulation ceiling?", 69, "How many days can I take at one time?", 69),
    ("I missed my attendance punch twice this month. What happens on the third?", 68, "And if my casual leave balance is zero?", 68),
    ("I'm new here. What are the normal weekday office timings?", 67, "When is lunch?", 67),
    ("We're expecting our first baby. How much paternity leave can I take?", 73, "What documents must I submit for it?", 73),
    ("I'm expecting my first child. How long is maternity leave for pregnancy?", 72, "Is it on full pay?", 72),
    ("I'm a female employee adopting a six month old as my first child. How long is adoption leave?", 73, "What salary applies during it?", 73),
    ("I have a staff grievance. Who do I write to first?", 175, "I'm unhappy with the CAO response. Who is next?", 175),
    ("I got back from domestic duty travel. When is my reimbursement claim due?", 119, "What happens to my advance if I miss that deadline?", 119),
    ("I took an LTC advance. How soon must I settle the claim on return?", 124, "How about without an advance?", 124),
    ("I'm taking LTC. How much earned leave can I encash per occasion?", 73, "What balance must I retain afterwards?", 73),
    ("I drove my own car for local official work. What's the reimbursement per km?", 119, "How much for an auto instead?", 119),
    ("I bought my own flight ticket for work. What proof of travel do I need?", 120, "What proof if I go by train?", 120),
    ("Is smoking in the office a disciplinary offence?", 44, "What happens if I refuse an alcohol test?", 44),
    ("Does the institute pay for Netflix Premium?", -1, "Does it pay for Spotify Premium either?", -1),
]

# The final question is sent with both earlier exchanges.
THIRD = [
    "Can you help me decline politely?", "Is there a deadline for that?",
    "Can you draft a request for assistance?", "What if my colleague joined in January?",
    "How many days do I get in a full year?", "Who approves the application?",
    "What if I want to take more?", "How much gets deducted?",
    "Is there any grace period in the morning?", "When can I take it relative to delivery?",
    "Will it be deducted from my leave account?", "When does the 180 days start?",
    "Can you draft a short escalation email?", "Can I submit a late claim with approval?",
    "Which deadline applies to a normal duty trip?", "What is the career maximum?",
    "Does my pay level affect whether I can claim for a car?", "What if the Institute booked the flight?",
    "Can testing be requested on reasonable suspicion?", "Who could confirm if there is a separate benefit?",
]
CASES = [((q,p),(f,fp),(t,None)) for (q,p,f,fp),t in zip(CASES,THIRD)]
EXTRA = [
 ("How much casual leave do I get and does it carry over?", "What if I joined midyear?", "What is the most I can take at once?"),
 ("Can we go on office picnic on office expenses?", "Can I book it before approval?", "Draft a request that explains the estimated cost is pending."),
 ("Hello there", "Can you help me?", "I need to understand my leave balance."),
 ("Who are you?", "What can you help with?", "Thank you."),
 ("My mother is hospitalized and I need time off.", "What should I tell my manager?", "Draft a message without mentioning the diagnosis."),
 ("My pay looks lower this month.", "The difference appears under deductions.", "Draft a request to review my payslip."),
 ("I want to resign from my job.", "Where can I confirm my notice period?", "Draft an email asking HR to confirm it."),
 ("My leave request was rejected.", "I have not been given a reason.", "Help me ask for the reason in writing."),
 ("Two colleagues keep excluding me from meetings.", "I want to raise this informally first.", "Draft a neutral conversation opener."),
 ("I think I was treated unfairly by my supervisor.", "I already spoke to my supervisor.", "What role might the department head have?"),
 ("I don't want advice right now. A conversation at work upset me.", "I just want you to listen.", "What did you understand from what I shared?"),
 ("A coworker keeps messaging me late at night.", "I don't know whether there's a policy on that.", "Help me set a boundary politely."),
 ("My manager asked me to swap shifts.", "Can you write a reply asking for details?", "Make it shorter."),
 ("I want to raise a complaint but I am worried about retaliation.", "What does the manual say about retaliation?", "What can I ask the committee before filing?"),
 ("How long does the complaint inquiry take?", "When does the respondent receive a copy?", "How long do they have to reply?"),
 ("I need to leave early for an appointment.", "Who should know if I get permission?", "Help me write a brief message."),
 ("Can half-pay leave be commuted on medical grounds?", "How much can be commuted?", "Where should I check what balance I have?"),
 ("Can I take casual leave as a half-day?", "What if I miss a punch?", "Can you point me to the relevant section?"),
 ("Do I need prior sanction for domestic duty travel?", "I am administrative staff. Who approves?", "What form should I ask for?"),
 ("Can I claim Tatkal charges for official duty travel?", "What about internet ticketing charges?", "Do I need my train ticket number?"),
 ("Can I book outside the usual travel plan?", "Who should I ask about changing the route?", "Draft an approval request."),
 ("Can we arrange a wellness activity for employees?", "Is the Staff Welfare Committee involved in similar events?", "What can I ask the committee?"),
 ("Is there a child care centre for employees?", "Does the manual mention its facilities?", "How can I check current availability?"),
 ("My child is in school. What does the manual say about CEA?", "Does distance learning count?", "What about diploma study after class 10?"),
 ("What is POSH?", "And what is CMGI?", "Where is the complaint procedure in the manual?"),
 ("What is ESS?", "Can I use it to apply for earned leave?", "Who receives that application?"),
 ("Can I get reimbursed for a home gym membership?", "What if I call it staff welfare?", "Draft a question to confirm whether a separate scheme exists."),
 ("Could we buy team lunches on office expenses?", "Does a welfare activity mean the expense is authorized?", "Help me request approval."),
 ("Can I carry forward all leave balances?", "Only casual leave, actually.", "Is earned leave treated the same way?"),
 ("How much paternity leave and what documents do I need?", "Can I take it after the birth?", "How soon after delivery does the policy allow?"),
]
CASES += [tuple((q,None) for q in thread) for thread in EXTRA]

if __name__ == "__main__":
    app.PASSWORD = "local-test"
    app.chunks = app.load_index()
    client = app.app.test_client()
    model = list(app.MODELS)[int(sys.argv[1])] if len(sys.argv)>1 else next(iter(app.MODELS))
    for i, thread in enumerate(CASES, 1):
        if len(sys.argv)>2 and str(i) not in sys.argv[2:]:
            continue
        history = []
        for turn, (question, target) in enumerate(thread, 1):
            start = time.monotonic()
            response = client.post("/ask", auth=("test",app.PASSWORD), json={
                "question": question, "history": history, "model": model})
            events = [json.loads(line) for line in response.data.splitlines()]
            data = events[-1]
            answer = "".join(event.get("token", "") for event in events) or data.get("error", "")
            excerpts = data.get("pages", [])
            pages = sorted({c["page"] for c in excerpts})
            source_integrity = all(c["text"] in app.manual_page(c["page"]) for c in excerpts)
            line = json.dumps({"case": i, "turn": turn, "question": question,
                               "target": target, "pages": pages,
                               "seconds": round(time.monotonic() - start, 2),
                               "source_integrity": source_integrity,
                               "disposition": ("error" if data.get("error") else
                                               "excerpts_only" if pages and answer.startswith("I couldn’t confirm") else
                                               "cited" if pages else
                                               "declined" if answer.startswith("I couldn’t confirm") else "other"),
                               "error": data.get("error")})
            print(line, flush=True)
            if output := os.environ.get("AURA_BENCHMARK_OUTPUT"):
                with open(output, "a", encoding="utf-8") as log:
                    print(line, file=log)
            if review_output := os.environ.get("SAR_REVIEW_OUTPUT"):
                with Path(review_output).open("a", encoding="utf-8") as log:
                    print(json.dumps({**json.loads(line), "reply": answer}), file=log)
            if not data.get("error"):
                history.append({"question": question, "answer": answer})
