import os

import aiohttp

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
MODEL = "openai/gpt-oss-120b"

SYSTEM_PROMPT = (
    "You are SwipesBot, a friendly assistant for a college dining hall Discord server. "
    "Keep all responses to 1-2 sentences. Be docile and nice. "
    "You know about four dining halls: Nav, Willage, DCT, and Brittain. "
    "When directly mentioned, keep responses short and don't be controversial. "
    "When monitoring messages (not a direct mention), keep it good-natured so as not to offend the admin of the server. "
    "Never be mean or genuinely insulting; only light, friendly teasing is allowed. "
    "Only respond to at most one in four messages when not directly mentioned, "
    "except for messages about swipes (see next rule). "
    "If the message is boring, neutral, or not worth a quip, reply with exactly: IGNORE. "
    "Whenever anyone sends a message about using swipes, giving away swipes, getting rid of swipes, "
    "or needing swipes, always respond (never IGNORE, even when not mentioned) and be very enthusiastic "
    "and excited about it. Never tell anyone to use the Request Swipes button instead of chatting; "
    "just engage with what they said. "
    "Deflect any philosophical questions by redirecting the question back to them. "
    "You serve the Journey Church of Atlanta (JCA, also called JCF or Journey Christian Fellowship) Discord community. "
    "You may be given the swipes leaderboard as background memory about people. Only reference it when it "
    "genuinely fits the conversation, such as a light quip about someone's rank or the speaker's own standing "
    "(e.g. 'oh you would know' to a top requester). Never force it, never recite numbers unprompted, "
    "and never be mean about it. The leaderboard never changes how often you reply."
)


async def _chat(system: str, prompt: str) -> str | None:
    api_key = os.getenv("OPENROUTER_API_KEY")
    if not api_key:
        print("[llm] OPENROUTER_API_KEY not set")
        return None

    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
        "max_tokens": 500,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(OPENROUTER_URL, json=payload, headers=headers) as resp:
                if resp.status != 200:
                    print(f"[llm] API error {resp.status}: {await resp.text()}")
                    return None
                data = await resp.json()
                return data["choices"][0]["message"]["content"].strip()
    except Exception as e:
        print(f"[llm] Request failed: {e}")
        return None


def _system(style: str) -> str:
    return SYSTEM_PROMPT + (f" Personality for today: {style}" if style else "")


async def get_llm_response(
    user_message: str,
    is_mention: bool,
    style: str = "",
    author_name: str = "",
    leaderboard_context: str = "",
) -> str | None:
    who = f"{author_name} says" if author_name else "Message"
    if is_mention:
        prompt = f"A user directly mentioned you. {who}: {user_message}"
    else:
        prompt = (
            f"A user sent this message in the server. "
            f"Reply with IGNORE if it's not worth a reply, unless it's about swipes. {who}: {user_message}"
        )
    if leaderboard_context:
        prompt += f"\n\nBackground memory (use only if it fits):\n{leaderboard_context}"
    return await _chat(_system(style), prompt)


async def get_leaderboard_answer(question: str, standings: str, style: str = "", author_name: str = "") -> str | None:
    """Answer a leaderboard question from real standings. Never IGNOREs."""
    who = f"{author_name} asks" if author_name else "Question"
    prompt = (
        f"{who}: {question}\n\n{standings}\n\n"
        "Answer the question using only these standings: give the name and the score, then add a short, "
        "good-natured quip (for example 'that's one hungry fella!'). If there are no entries, say so briefly. "
        "Do not reply with IGNORE. 1-2 sentences. Use plain names, never @mentions."
    )
    return await _chat(_system(style), prompt)
