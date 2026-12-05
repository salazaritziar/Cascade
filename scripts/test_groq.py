import os
import requests
from dotenv import load_dotenv

load_dotenv()
key = os.getenv("GROQ_API_KEY")
print("Key found:", bool(key))

resp = requests.post(
    "https://api.groq.com/openai/v1/chat/completions",
    headers={"Authorization": f"Bearer {key}"},
    json={"model": "openai/gpt-oss-120b",
          "messages": [{"role": "user", "content": "Say hello in Catalan."}]},
    timeout=60,
)
print(resp.status_code)
print(resp.json())