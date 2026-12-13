import os, re, json, asyncio, subprocess
from datetime import datetime, timezone, timedelta
from telethon import TelegramClient
from telethon.sessions import StringSession
from openai import OpenAI

BOT = "tdsiitmbot"
llm = OpenAI(base_url="https://aipipe.org/openai/v1", api_key=os.environ["AIPIPE_TOKEN"])
MODEL = "gpt-4.1-mini"
os.makedirs("/tmp/work", exist_ok=True)
# the model's shell gets a clean environment, so it cannot see any secrets
CLEAN_ENV = {"PATH": os.environ["PATH"], "HOME": "/tmp/work",
             "GIT_AUTHOR_NAME": "agent", "GIT_AUTHOR_EMAIL": "agent@example.com",
             "GIT_COMMITTER_NAME": "agent", "GIT_COMMITTER_EMAIL": "agent@example.com"}

def run_shell(cmd):
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                       timeout=120, cwd="/tmp/work", env=CLEAN_ENV)
    return (r.stdout + r.stderr)[-4000:]

TOOLS = [{"type": "function", "function": {
    "name": "run_shell", "description": "Run a bash command and return its output",
    "parameters": {"type": "object", "properties": {"cmd": {"type": "string"}}, "required": ["cmd"]}}}]

PROMPT = """Complete this timed task from a course bot:
---
{task}
---
Use run_shell to do the work. Write strings with printf '%s' so no trailing newline is added.
Verify your result. Reply with ONLY the final answer value (for example the 40-character hash).
Do not include any command like /answer or /test_agent, no explanation, no markdown. {fb}"""

def solve(task, fb=""):
    msgs = [{"role": "user", "content": PROMPT.format(task=task, fb=fb)}]
    for _ in range(8):
        m = llm.chat.completions.create(model=MODEL, messages=msgs, tools=TOOLS).choices[0].message
        msgs.append(m)
        if not m.tool_calls:
            return (m.content or "").strip().strip("`")
        for c in m.tool_calls:
            msgs.append({"role": "tool", "tool_call_id": c.id,
                         "content": run_shell(json.loads(c.function.arguments)["cmd"])})
    raise RuntimeError("too many tool steps")

def prefix(task):
    m = re.search(r"/(?:answer\s+[\w-]+|test_agent)(?=\s+[A-Z]{3,}\b)", task)
    return m.group(0) if m else None

async def main():
    async with TelegramClient(StringSession(os.environ["TG_SESSION"]),
                              int(os.environ["TG_API_ID"]), os.environ["TG_API_HASH"]) as tg:
        msgs = await tg.get_messages(BOT, limit=60)
        answered = {m.reply_to_msg_id for m in msgs if m.out and m.reply_to_msg_id}
        fails = {}
        for s in await tg.get_messages("me", limit=100):
            mm = re.match(r"AGENT_FAIL (\d+)", s.raw_text or "")
            if mm: fails[int(mm.group(1))] = fails.get(int(mm.group(1)), 0) + 1
        cutoff = datetime.now(timezone.utc) - timedelta(hours=12)
        done = 0
        for m in reversed(msgs):
            if m.out or m.date < cutoff or m.id in answered or fails.get(m.id, 0) >= 3:
                continue
            task = m.raw_text or ""
            t = task.lower()
            if not ("reply to this message to submit" in t or "/test_agent" in t) or "no answer was received" in t:
                continue
            pre = prefix(task)
            if not pre:
                continue
            fb, sent = "", False
            for _ in range(3):
                try:
                    ans = solve(task, fb).strip()
                    if "hash" in t:
                        hs = re.findall(r"\b[0-9a-f]{40}\b", ans)
                        ans = hs[0] if len(hs) == 1 else ""
                    elif "\n" in ans:
                        ans = ""
                    if ans:
                        await tg.send_message(BOT, f"{pre} {ans}", reply_to=m.id)
                        await tg.send_message("me", f"Answered task {m.id}")
                        sent = True; done += 1
                        break
                    fb = "Last attempt was not one clean answer value. Return only the value."
                except Exception as e:
                    fb = f"Error: {type(e).__name__}"
            if not sent:
                await tg.send_message("me", f"AGENT_FAIL {m.id}")
        print(f"checked {len(msgs)} messages, answered {done}")

asyncio.run(main())
