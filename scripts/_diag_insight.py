import os
from dotenv import load_dotenv
load_dotenv()
print("API key present:", bool(os.environ.get("ANTHROPIC_API_KEY")))
import anthropic
client = anthropic.Anthropic()
try:
    r = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=256,
        system="Respond with JSON only.",
        messages=[{"role": "user", "content": "Say {\"summary\":\"hi\",\"bullets\":[\"a\",\"b\",\"c\"]}"}],
    )
    print("STOP REASON:", r.stop_reason)
    print("CONTENT:", r.content)
except Exception as e:
    print("EXC TYPE:", type(e).__name__)
    print("EXC:", repr(e))
