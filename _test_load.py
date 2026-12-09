import sys, time
from llama_cpp import Llama

path = sys.argv[1]
n_ctx = int(sys.argv[2]) if len(sys.argv) > 2 else 2048
print(f"loading: {path}")
t0 = time.time()
llm = Llama(model_path=path, n_ctx=n_ctx, n_threads=4, verbose=False)
print(f"loaded in {time.time()-t0:.1f}s")
t1 = time.time()
out = llm.create_chat_completion(
    messages=[
        {"role": "system", "content": "You are Javes, a brief helpful assistant."},
        {"role": "user", "content": "In one short sentence, what are you?"},
    ],
    max_tokens=60, temperature=0.6,
)
ans = out["choices"][0]["message"]["content"].strip()
dt = time.time() - t1
print(f"ANSWER: {ans}")
print(f"tok/s approx: {out['usage']['completion_tokens']/max(dt,0.001):.1f}")
