# Answering multi-hop questions with Arien-One

Some questions can't be answered from one search. "Which city was the CEO of the company that acquired North Quay born in?" needs three facts from three documents: the acquisition announcement names the buyer, the buyer's leadership page names its CEO, and a biography gives the birthplace. Only the first of them mentions North Quay, so a search for the original question won't reach the other two.

The most effective way to answer these, and the way the strongest research systems do it, is to let a reasoning model work in steps: search, read what came back, decide what's still missing, and search again with what it learned. Arien-One is built to be the search behind each of those steps.

- **Each step is quick.** Lookups come back in a few milliseconds and ordinary questions in tens of milliseconds, so an agent can take several steps within one turn of a conversation.
- **Each step is repeatable.** The same query against the same index returns the same passages in the same order, so a reviewer can rerun the agent's searches and see exactly the evidence it saw.
- **Each step stays within the person's access.** Every request is checked against the access of the person the agent works for. Nothing they shouldn't see enters the chain, and documents they can't read never influence what the agent finds or where it looks next.
- **Each step is on record.** Every response carries a `plan_id`, and together those IDs show the path the agent took to its answer.

## The loop

Your agent drives, and Arien-One answers each step.

1. Send the person's question to `POST /v1/retrieve` at the `interactive` budget.
2. Give the passages in `evidence` to your model with the original question, and ask it to answer citing passage `id`s, or to write the next search.
3. If Arien-One abstains, use any passages in `closest` as leads for the next search. Only cite passages returned in `evidence`.
4. Send the next search with the same credentials. "Who is the CEO of Halden Group?" works far better than the original question again.
5. Repeat until the model can answer, a search adds nothing new, or the agent reaches its step limit.

A minimal version in Python:

```python
import requests

ARIEN = "https://arien.acme.com/v1/retrieve"
MAX_STEPS = 5

def search(query, headers):
    body = {"query": query, "budget": "interactive", "on_miss": "fail"}
    reply = requests.post(ARIEN, json=body, headers=headers, timeout=10)
    reply.raise_for_status()
    return reply.json()

def answer(question, headers, model):
    seen, trail, searched = {}, [], set()
    query = question
    for _ in range(MAX_STEPS):
        if not query or query in searched:
            break
        searched.add(query)
        result = search(query, headers)
        trail.append(result["plan_id"])
        if result["abstained"]:
            leads = result.get("closest") or []
            if not leads:
                break
            query = model.follow_up(question, query, leads)
            continue
        new = [p for p in result["evidence"] if p["id"] not in seen]
        if not new:
            break                          # nothing new to read
        seen.update({p["id"]: p for p in new})
        step = model.next_step(question, list(seen.values()))
        if step.answer and step.citations and all(c in seen for c in step.citations):
            return step.answer, step.citations, trail
        query = step.next_query
    return None, [], trail                 # say you don't know
```

`model.next_step` is your own prompt to whichever reasoning model you use. It returns an `answer` with the passage IDs it cites, or a `next_query`. Ask it to answer only from `evidence`.

`model.follow_up` asks the model for a new search or `None`. For example, if a passage in `closest` mentions Halden Group, ask “Did Halden Group acquire North Quay?” before looking up its CEO.

## Practical advice

**Use the person's access on every step.** Send their bearer token, or your agent's token with an `Arien-User-Statement` for the person it serves (see [Who is calling](HTTP-GUIDE.md#3-who-is-calling)). Each step is then checked against what that person should see.

**Pick the budget per step.** `interactive` suits most steps. Use `thorough` for a step that needs a wider search, and `instant` when the model is looking up an exact identifier it has just found, such as an invoice or account number.

**Choose how many passages to read.** If several companies bid for North Quay, the first results might cover only the bids. Increase `k` in that step’s `POST /v1/retrieve` request to give the model more passages to check for the final announcement.

**Ask for exact figures as facts.** When a step needs a number, such as spend this quarter or overdue invoices this week, name the entity in the request or call `POST /v1/facts`. The value comes back computed from your records, with its source, which is far more reliable than a model reading a number out of a passage.

**Keep the trail.** Store the `plan_id` from each step with the final answer. An operator can open any of them with `GET /v1/admin/audit/why/{plan_id}` to see what each step searched for and received.

**Stop early and say so.** If the agent runs out of leads or reaches its step limit without enough evidence, have it say it doesn’t know.

**Retry when busy.** Under heavy load a step can get `503` with the code `busy`. Wait for the `Retry-After` interval and try again. A retried step gets the same full search as any other.

**Over MCP, each `search` call is one step.** Agents connected through MCP follow the same loop, with the same access checks and the same record.
