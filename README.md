# Creative Copilot

A chat agent for marketing teams. It answers from two sources: a database of ad results, and the files a user uploads (PDF, TXT, MD). Numbers are calculated in SQL, claims from files link to the exact words they came from, and every step is traced.

**Live:** https://creative-copilot-web.vercel.app (free hosting: the first request can be slow, and all visitors share one free AI quota)

![An answer, with the quote behind one of its claims](docs/images/answer.png)

**Contents:** [Run it](#run-it) · [How it works](#how-it-works) · [How I approached it](#how-i-approached-it) · [Stack](#stack) · [Decisions and trade-offs](#decisions-and-trade-offs) · [Hard parts](#how-the-hard-parts-work) · [What breaks first](#what-breaks-first) · [Retrieval](#retrieval) · [Observability](#observability) · [Evaluation](#evaluation) · [Cost](#cost) · [Failures](#when-things-fail) · [Security](#security-and-privacy) · [Assumptions](#assumptions) · [Limitations](#known-limitations) · [Another week](#another-week)

## Run it

You need Docker Desktop (Compose 2.24 or newer; WSL2 on Windows). Nothing else is installed on your machine.

1. Copy `.env.example` to `.env` and set `GEMINI_API_KEY` ([free, no card](https://aistudio.google.com/apikey)). The Langfuse keys are optional.
2. Run `docker compose up --build`
3. Open http://localhost:3000. The API is on http://localhost:8000 (description at `/docs`).

The database is created, migrated and filled with 40 ads by itself. Two files to upload are in [sample_data](sample_data). Without a key the app still starts; chat and uploads then say which setting is missing.

| What | Command |
| --- | --- |
| Tests | `docker compose run --rm api pytest -p no:cacheprovider` |
| Evaluation (about 40 AI requests) | `docker compose run --rm api python -m app.resources.evaluation.runner` |
| Lint | `docker compose run --rm --no-deps api ruff check --no-cache .` |
| Check the keys | `docker compose run --rm api python -m scripts.smoke_test` |
| New ad dates (replaces the ads) | `docker compose run --rm api python -m scripts.seed_ads --reset` |

The [Makefile](Makefile) has short names for these (`make up`, `make eval`). It is optional.

**Port in use?** For the database set `DB_PORT=5433`. Ports 3000 and 8000 must be free: the page is built with the API's address, and the API allows only the page's address.

**Another provider.** Set `LLM_PROVIDER=openai_compatible` and the `OPENAI_COMPATIBLE_*` values for any server that supports tool calls (Qwen, OpenAI, vLLM). Three things to know: embeddings always use Gemini, so documents still need that key; no thoughts are shown; and no cost is shown for a model whose price is not in [llm_pricing.py](backend/app/utils/llm_pricing.py). This path has unit tests, but I have no complete live run of it: the server I tried refused tool calls. If you change `EMBEDDING_DIM`, start with an empty database (`docker compose down -v`) and upload again.

## How it works

```mermaid
flowchart LR
    UI["Next.js page"] -->|REST and live stream| API["FastAPI"]
    API --> A["LangGraph agent"]
    A -->|6 read-only tools| PG[("Postgres + pgvector<br/>ads, files, passages,<br/>chats, agent memory")]
    A --> G["Gemini"]
    API -->|new file| Q[("Redis queue")]
    Q --> W["Celery worker"]
    W -->|embeddings| G
    W --> PG
    API -.->|traces| LF["Langfuse"]
    W -.->|traces| LF
```

**A question.** The API checks that the chat belongs to this browser, applies the limits and takes a lock (one answer at a time per chat). The agent thinks, calls tools, reads the results and repeats until it can answer. Thoughts, steps and words are streamed as they happen. Code checks the citations while they stream by. The finished turn is saved with its steps, sources, tokens and cost.

**A file.** The API checks the type by content, stores the file and answers at once. A worker extracts the text, cuts it into passages, embeds them and marks the file ready. The page shows the progress.

**The agent is a LangGraph graph.** LangChain's `create_agent` builds and compiles it (`langgraph.graph.state.CompiledStateGraph`), so you won't find `StateGraph(` in this code. Its conversation is stored in Postgres by LangGraph's checkpointer and survives a restart. I kept the standard graph because the task is the standard loop, with one step of my own before it that shortens long chats:

```mermaid
flowchart LR
    S([start]) --> M["shorten a long chat"] --> L["model"]
    L -->|tool calls| T["tools"] --> L
    L -->|answer| E([end])
```

| Tool | For |
| --- | --- |
| `rank_ads` | "Which five ads had the best ROAS last month?" |
| `get_ads` | "Of those five…", or one ad by id |
| `aggregate_metrics` | Totals and ratios, per campaign, format, CTA or month |
| `list_documents` | Which files are there, and are they ready? |
| `read_document` | A whole short file, for summaries and rule checks |
| `search_documents` | Passages about one question |

![The steps and thoughts behind an answer](docs/images/thinking.png)

### Code layout

| Folder in [backend/app/resources](backend/app/resources) | Job |
| --- | --- |
| `ads` | Ad queries. All maths is SQL |
| `uploads` | Receiving, checking and storing files |
| `ingestion` | Extract, cut, embed, save; job state |
| `retrieval` | Search |
| `engine` | The agent: prompt, tools, memory, citations, streaming |
| `chat` | HTTP, turns, saved chats, access, limits |
| `evaluation` | Questions, checks, judge, runner |

HTTP code is in `views`, logic in `services`. The engine reaches data only through the services of `ads`, `uploads` and `retrieval`.

## How I approached it

I followed the data: numbers first, then documents, then the agent that needs both, then the screen, and full tracing and evaluation on top. Basic tracing came with the agent, because I needed it to debug. Each part had its own tests before the next one used it.

The risk in this task is not getting an answer. It is getting a wrong one that sounds right. So I decided early what must not be left to the model:

| Left to code | Why |
| --- | --- |
| Every metric, ranking and total | A model's arithmetic can't be trusted |
| Dates such as "last month" | The model does not know them reliably |
| Whether a quote is really in the file | Models make up citations |
| Counting words, emoji and exclamation marks in a hook | The model miscounted them in testing |
| Which files a chat may search | Must not depend on a prompt |

The model decides which tools to use, compares text with rules, and writes.

**What I left out, and why**

| Left out | Why |
| --- | --- |
| Video | A nice-to-have that I did not want to rush |
| Accounts and separate ads | A login alone separates nothing; it needs an owner on every ad. Chats and files are separated per browser |
| AI-written SQL | One wrong formula would be invisible. Typed queries answer fewer kinds of questions, but correctly |
| A custom graph, several agents | One loop is enough, and easier to trace |
| MCP server, evaluation in CI | Little value here for the time; a full evaluation also uses about 40 of the 500 free daily requests |

## Stack

| Part | Choice | Why, and what it costs |
| --- | --- | --- |
| Agent | LangGraph through LangChain's `create_agent` | Loop, saved state and streaming are solved. Less visible than a hand-written graph |
| Model | Gemini 3.5 Flash-Lite, thinking on | Free, calls tools well, returns thoughts. The larger Flash models were overloaded when I tried them |
| Storage and vectors | Postgres 16 + pgvector | Ads, files, vectors, chats and memory in one place, so one query and one transaction cover them. A vector database would be a second system for a few thousand rows |
| Background jobs | Celery + Redis, state in Postgres | Retries and crash recovery. A queue can lose or repeat a message, so the truth is in Postgres |
| API | FastAPI, SQLAlchemy async, Pydantic | Async suits slow AI calls. The same Pydantic model checks an input and describes the tool |
| Page | Next.js and TypeScript, exported as static files | No server needed for it |
| Tracing | Langfuse | Knows LangGraph, open source, free plan. Optional: without keys it is off |
| Hosting | Vercel + Neon | Free without a card. 4.5 MB per request, and Vercel's queue replaces Redis there |

## Decisions and trade-offs

| Decision | Why | Cost |
| --- | --- | --- |
| Six narrow tools | Easy to choose, test and read in a trace | A new kind of question may need a new tool |
| `read_document` besides search | With search alone, one run missed the Claims rules and approved "Doctors say this blanket cures insomnia" | More tokens for rule checks |
| The model cites `[S1: exact words]`; code checks them | A made-up source is dropped, and a quote counts only if it is really in the passage | Streaming holds text back inside an open bracket |
| Typed ad queries, ratios as ratio of sums | A small ad must not weigh as much as a big one | Fixed set of metrics |
| A lock in Postgres instead of a "busy" flag | It disappears with the connection if a server dies | One connection per running answer, kept outside the pool |
| Files belong to a chat; the same file is stored once | Two brand guides never mix, and a known file is ready at once | Uploading reveals whether the file was already known |
| Long chats: recent turns whole, older ones as question and answer, then a summary | Nine questions in one chat went from 233,862 to about 138,000 tokens (one run each, the summary forced early) | A summary is one more request |
| Own code for that, not LangChain's `SummarizationMiddleware` | That one deletes old messages, and with them the sources and the list behind "those five" | About 130 lines to maintain |
| A second file with the same name becomes `guide (2).pdf`, and the agent asks which one | Answering from the wrong version is worse than asking | One more message |
| Limits counted in Postgres | Hold across several servers, also when requests come at once | They count questions, not AI requests |

**One decision I reversed.** Gemini attaches hidden "thought signatures" to its answers, and they are paid for again in every call. Removing them from earlier turns saved 39% of the tokens in a test chat, but in 2 of 4 runs of one question the model wrote its reasoning into the answer. A turn is now sent whole or as plain text, never in part (4 runs, no leak).

## How the hard parts work

**Jobs: at least once, made harmless.** Celery acknowledges late and prefetches one job, so a killed worker's job is delivered again. A job may therefore run twice or concurrently. Three things make that safe: a Postgres advisory lock per file (it disappears with the connection, so a crash can't leave it behind), the attempt is counted *before* the work (a file that crashes the worker can't loop), and saving replaces all passages of the file in one transaction.

**The database and the queue can't be written together.** The file is committed first and queued after. If queueing fails, the file is marked failed and the user is told. If the message is lost later, a sweep finds files that have been waiting too long; it runs at worker start and when a status is read, because on Vercel no worker ever starts.

**One answer at a time per chat,** across servers: a session-level advisory lock, tried and not waited for. It lasts a whole turn, so it has connections outside the pool. With pooled ones, 16 turns at once took every connection and waited for each other: 7 of them failed after 33 s. Limits use a transaction-level lock around count and insert; without it, six questions at the same moment all passed a limit of two.

**Streaming a ReAct agent.** Text before a tool call is not the answer, and that is known only when the call arrives. The first 120 characters of each reply are held back; if a call still follows later, a `reset` event takes the text back. Citations are cleaned by a small state machine that buffers only inside an open bracket. The turn runs as its own task, so a closed browser, a time limit and a lost database all end in the same place: saved, unlocked, last event sent.

**Memory.** The checkpoint keeps every message. What the model *sees* is worked out per call: recent turns whole, older ones as question and answer, then a rolling summary in the agent's state. Sources and ranked ads travel as tool artifacts in the saved messages, so "those five" and earlier citations survive both shortening and a restart. The summary is sent as data in a user message, not in the system prompt, because it contains words of users and files. A file that is removed is also hidden from saved tool results.

**Tracing across threads and forks.** LangChain runs callbacks in a thread, which loses the current span, so search steps hung in the wrong place until the handler ran inline. Every Celery child makes its own Langfuse client, because sender threads don't survive a fork. On Vercel traces are flushed before the function ends.

## What breaks first

| If there is more of this | What breaks | What I would do |
| --- | --- | --- |
| Users | The AI quota, long before anything else | Paid key, limits by request and token |
| Passages per chat | Exact vector search gets slow. There is no index on purpose: it misses nothing | HNSW, after measuring recall against exact search |
| Turns at once | Database connections: one per running turn | Transaction pooling where possible; a lock with an expiry in Redis |
| Servers | Connections again: every copy has its own pools. Nothing is shared in memory; a running answer lives on one server | Smaller pools, a pooler in front |
| Files | Bytes in Postgres; a request passes through the API | Object storage with presigned uploads |
| Chats | Search by `ILIKE` reads a visitor's chats in full | Trigram index |
| Companies | One ads table, no accounts | Tenant id on every row and Row-Level Security |

## Retrieval

**Cutting.** Headings cut the text; size is only a cap: 2,000 characters (about 500 tokens) with up to 320 repeated. Every line keeps its page (PDF) or line number (text), so a citation can name it. The section's name is embedded with its text.

**Search** is hybrid: cosine similarity in pgvector and Postgres full-text search, joined with Reciprocal Rank Fusion, in one SQL statement limited to the chat's files. The keyword side is `ts_rank_cd`, which is not BM25: it does not weigh rare words.

**"Not covered" takes two steps.** Passages below a similarity of 0.61 are dropped, and the model must then judge whether the rest answers the question. A cutoff alone can't decide: in my test, covered questions scored from 0.65, but uncovered ones up to 0.69 (25 questions, two files).

**Chunk size, measured** on a made-up handbook (24,607 characters, 36 questions, meaning only):

| Cutting | Chunks | Right one first | In the first three | Tokens per search |
| --- | --- | --- | --- | --- |
| Mine, 1,000 | 42 | 35 | 36 | 1,134 |
| **Mine, 2,000 (used)** | 24 | 31 | 36 | 1,883 |
| Mine, 4,000 | 12 | 36 | 36 | 3,075 |
| LangChain recursive, 1,000 | 31 | 31 | 35 | 1,203 |
| LangChain recursive, 2,000 | 16 | 26 | 36 | 2,667 |

The agent gets six passages, so all of mine work. I kept 2,000 because it needs fewer embeddings (they count against the free quota) and lets longer files be read whole. 1,000 ranks a little better; with a paid key I would test it on real files. This is one artificial text, so I would not read more into it.

## Observability

Each question is one trace and so is each upload, grouped by chat. A question's trace shows every graph step, model call and tool call with inputs, outputs, tokens, time and cost, including the thoughts. Inside a search it also shows the passages that were **dropped**, with their scores. An upload's trace has extract, cut, embed (tokens and cost) and save. Failed questions and uploads are traced with their cause.

**To see traces:** create a free project on [Langfuse](https://cloud.langfuse.com), put its keys in `.env`, set `LANGFUSE_BASE_URL` to its region, and restart. The id in the page's address (`?c=…`) is the session. Without Langfuse, the panel above each answer shows the steps, their inputs and times, and the line below it shows tokens and cost.

**A question.** "Do the hooks of our five ads with the highest CTR follow the brand guide?", asked on the live site:

![Langfuse trace of a question: every graph step, model call and tool call with time and cost](docs/images/trace-q3.png)

14.1 s, 26,232 tokens, $0.0166, the same cost as under the answer in the app. About three quarters of the time and of the cost is the last model call, which compares the hooks with the rules; the three tools took 0.03 s together. So to make this faster, the model call is the place to look, not the database.

**A refusal.** "What does the brand guide say about discounts?" The best passage scored 0.605, below the cutoff of 0.61. `find_passages` lists it with `returned: false`. The trace also shows a weakness: five searches before the model gave up.

![Langfuse trace of a question that the files do not cover](docs/images/trace-search.png)

**An upload.** Same session as the chat.

![Langfuse trace of an upload: extract, cut, embed, save](docs/images/trace-upload.png)

**From a bad answer to its cause:** right tool? right arguments? right data back? If all three are right, it was the model or the prompt.

*Example.* I broke it on purpose: a cutoff of 0.95 and no reading of whole files. "Which call-to-action wording is recommended?" failed with "too many steps". In the trace, `search_documents` says "Nothing relevant", but `find_passages` inside it shows the right passage (page 3, similarity 0.682) with `returned: false` and `min_similarity: 0.95`. Search had worked; the cutoff was wrong.

## Evaluation

Ten questions in [dataset.yaml](backend/app/resources/evaluation/dataset.yaml): the brief's five and similar ones, over data, documents, both, a follow-up, a refusal and an unknown ad. Expected values are worked out from the database by separate SQL at run time, so they don't repeat a mistake of the app's own queries. Code checks first (ads, order, numbers, citations, refusal). Where wording matters, a model then grades against a written reference.

**Last run (1 December 2026): 10 of 10**, median 3.7 s per question. Results: [reports/evaluation.json](reports/evaluation.json). With Langfuse keys, a run also appears there as an experiment.

Ten questions show that the main paths work, not that rare mistakes don't happen. The judge is the same model as the assistant; given seven wrong answers it scored all of them 0.

**Tests:** 378 backend tests on a real Postgres with a scripted model, so they need no key, and 37 for the page's logic. [CI](.github/workflows/ci.yml) runs both on every push.

## Cost

At paid prices, from the evaluation above. The free plan charges nothing.

| | Cost |
| --- | --- |
| Question, median | $0.0040 |
| Question, average (range) | $0.0052 ($0.0013 to $0.0138) |
| Upload of `brand_guide.pdf` (4 pages) | about $0.0001 |
| Largest file accepted (250 passages) | about $0.02 |

Chat costs come from the tokens Gemini reports, thinking included. Embedding tokens are estimated, because the API does not report them.

## When things fail

| What | Result |
| --- | --- |
| Worker dies in the middle of a file | Delivered again; three attempts, then failed with a reason. Running twice leaves one set of passages |
| Queue is down | The upload says so at once; uploading again retries |
| Browser closes, or Stop | The turn is saved as interrupted; a half-done tool call is repaired before the next question |
| API or database stops during an answer | A clear message and Retry; the next question works once it is back |
| Gemini busy, quota used up, or an empty or blocked reply | A message for each |
| Two questions at once in a chat | The second is refused: "still being answered" |
| Langfuse unreachable | Nothing changes for the user |
| Empty, broken, scanned, protected or mislabelled file | A message for each |

## Security and privacy

- **Keys** are only on the server, in environment variables. The Git history was scanned with gitleaks.
- **Access:** a chat can be used only with the random id of the browser that started it. One check covers all addresses of a chat, and a test tries each of them as a stranger. This is not a login: whoever copies the id has the chats.
- **Prompt injection:** text from files reaches the model inside marked blocks, as data. The tools only read. Pictures in model output are never loaded, because their address could carry chat text to a stranger.
- **Errors** have a short message and an id; details stay in the log.
- **Limits:** 15 questions a minute and 150 a day for all visitors together, 40 a day per browser; upload and storage limits.
- **Removing a file** deletes it and its embeddings unless another chat uses it. Answers already written and traces stay.
- On Gemini's free plan Google may use the data, so please use made-up files. API description and worker check are off in production.

## Assumptions

Where the brief left room, this is what I assumed.

| Unclear | What I assumed | Why |
| --- | --- | --- |
| **"Best ROAS last month"** | The ads *launched* in the previous calendar month, ranked by their total ROAS. The answer names the month and says that it means launch dates | The schema has one total per ad and a launch date, no results per day. So what an ad earned within one month can't be calculated from it, and an estimate would break the rule that numbers come from the data |
| **Which day is "today"** | Pakistan time (`APP_TIMEZONE`) | Servers run in UTC. On the first of a month, between midnight and 5 am in Pakistan, UTC would give the wrong month |
| **"Where in it the information came from"** | The page of a PDF, the line of a text file, and the exact words | Text files have no pages |
| **Whose data it is** | The 40 made-up ads are shared by everybody; chats and files belong to the browser that created them | The brief lists separating users as optional |
| **Size of a file** | Up to 10 MB locally, 4 MB on the live site | Vercel refuses requests over 4.5 MB |

## Known limitations

- **Code does not check the numbers in the text.** SQL calculates them and the tools return them, but the model types them into its answer, so it could copy one wrongly. Against that, the rows and formulas are shown under the answer, and the evaluation compares the numbers with the database in four of its ten questions. The fix is number 2 under [Another week](#another-week).
- Ads are shared, and there are no accounts.
- 500 free chat requests a day for our model, and 15 a minute; a question takes 2 to 5. Our own limit counts questions, so Google's can come first.
- "Not covered" questions can take several searches (up to 6 seen).
- **Keyword search can't rescue a passage on its own.** Search by keyword and by meaning each return up to 20 candidates, but every candidate below a similarity of 0.61 is then dropped. A passage with the exact word, such as a product code, is lost if its meaning is far from the question. I also have not measured how much each of the two searches contributes.
- No text recognition for scans, no tables or columns, no virus scan. Heading rules can be wrong for unusual layouts. Very long files can fail on the free embedding quota.
- The live ads were seeded on 1 December 2026; "last month" will be empty from January until they are seeded again.
- **Three packages import each other.** `chat` calls `uploads` to delete files, `uploads` calls `ingestion` to process them, and that order is right. But `ingestion` reads tables that live in `uploads` and `chat`, and `uploads` takes the access check from `chat`, which closes the circle. I would move these tables and the check into one module below all three. Then imports go one way: `chat` → `uploads` → `ingestion` → tables.

## Another week

In this order. Nothing here is built.

| # | What | How, and how I would know it worked |
| --- | --- | --- |
| 1 | **Authentication and tenants** | OIDC login with short-lived tokens in place of the browser id; `tenant_id` on ads, files and chats; Postgres Row-Level Security as the second barrier. Test: every address and every tool as a user of another tenant |
| 2 | **Check the numbers in answers** | Extract every number from the answer and match it with the tool results of the turn; flag or regenerate. Measure: wrong numbers planted in test answers that are caught |
| 3 | **Evaluation that can fail a release** | 50 to 100 questions from real traces, a judge from another provider calibrated against my own grades, several runs per question, a gate in CI. Report pass rate with its spread, cost and p95 time |
| 4 | **Retrieval by numbers** | A labelled set on real files; recall@k and nDCG for keyword, meaning, both, BM25 and a reranker; then chunk size. Also decide there how many searches a "not covered" may take |
| 5 | **Long-term memory** | What a team prefers and decided, across chats, in LangGraph's [store](https://docs.langchain.com/oss/python/langgraph/add-memory), one namespace per tenant and user. Written after a turn, visible and deletable by the user, never numbers (they go stale) and never text from files (prompt injection that would last). Measure: does it help on a set of follow-up chats, and how often is an old memory wrong? |
| 6 | **Model routing and fallback** | Small model for simple look-ups, a larger one for rule checks, another provider when one is down. Decide by the evaluation, not by feeling |
| 7 | **Operations** | Metrics and alerts (error rate, p95, queue age, cost per tenant), a load test with a fake model, a runbook, browser tests in CI |
| 8 | **Safety tests** | A set of hostile files (hidden instructions, fake sources, links) run in CI; a content security policy for the page |
| 9 | **Data life cycle** | Retention, complete deletion including checkpoints and traces, object storage, resumable embedding |
| 10 | **More kinds of files** | Video as passages with timestamps, text recognition, tables |

I would start with 1 and 2 because they are the two claims this version can't make: that one customer can't see another's ads, and that every number in the text is the one from the database.
