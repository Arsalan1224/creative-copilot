# Creative Copilot

A chat agent for marketing teams. It answers from two sources: a database of ad results, and the files a user uploads (PDF, TXT, MD, and short videos in MP4 or MOV). Numbers are calculated in SQL, claims from documents link to the exact words they came from, claims about a video to the moment in it, and every step is traced.

**Live:** https://creative-copilot-web.vercel.app (free hosting: the first request can be slow, and all visitors share one free AI quota)

![An answer, with the quote behind one of its claims](docs/images/answer.png)

**Contents:** [Run it](#run-it) · [How it works](#how-it-works) · [How I approached it](#how-i-approached-it) · [Stack](#stack) · [Decisions and trade-offs](#decisions-and-trade-offs) · [Hard parts](#how-the-hard-parts-work) · [What breaks first](#what-breaks-first) · [Retrieval](#retrieval) · [Observability](#observability) · [Evaluation](#evaluation) · [Cost](#cost) · [Failures](#when-things-fail) · [Security](#security-and-privacy) · [Assumptions](#assumptions) · [Limitations](#known-limitations) · [Another week](#another-week)

## Run it

You need Docker Desktop (Compose 2.24 or newer; WSL2 on Windows). Nothing else is installed on your machine.

1. Copy `.env.example` to `.env` and set `GEMINI_API_KEY` ([free, no card](https://aistudio.google.com/apikey)). The Langfuse keys are optional.
2. Run `docker compose up --build`
3. Open http://localhost:3000. The API is on http://localhost:8000 (description at `/docs`).

The database is created, migrated and filled with 40 ads by itself. Two documents to upload are in [sample_data](sample_data); for video, use any short MP4 or MOV of your own. Without a key the app still starts; chat and uploads then say which setting is missing.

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

**A file.** The API checks the type by content, stores the file and answers at once. A worker extracts the text, cuts it into passages, embeds them and marks the file ready. The page shows the progress. A video is watched by Gemini instead ([how](#how-the-hard-parts-work)); everything after that is the same.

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
| `read_document` | A whole short file, or the timeline of a video |
| `search_documents` | Passages about one question |

![The steps and thoughts behind an answer](docs/images/thinking.png)

### Code layout

| Folder in [backend/app/resources](backend/app/resources) | Job |
| --- | --- |
| `ads` | Ad queries. All maths is SQL |
| `uploads` | Receiving, checking and storing files |
| `ingestion` | Extract or watch, cut, embed, save; job state |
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
| Gemini watches a video once, at upload, and its notes are stored like passages of a document | One request per video, a question costs the same as before, and search, citations and the six tools stay as they are. Speech, text on screen and picture share one clock | The notes are the AI's words. What they miss can't be asked later |
| A second file with the same name becomes `guide (2).pdf`, and the agent asks which one | Answering from the wrong version is worse than asking | One more message |
| Limits counted in Postgres | Hold across several servers, also when requests come at once | They count questions, not AI requests |

**One decision I reversed.** Gemini attaches hidden "thought signatures" to its answers, and they are paid for again in every call. Removing them from earlier turns saved 39% of the tokens in a test chat, but in 2 of 4 runs of one question the model wrote its reasoning into the answer. A turn is now sent whole or as plain text, never in part (4 runs, no leak).

## How the hard parts work

**Jobs: at least once, made harmless.** Celery acknowledges late and prefetches one job, so a killed worker's job is delivered again. A job may therefore run twice or concurrently. Three things make that safe: a Postgres advisory lock per file (it disappears with the connection, so a crash can't leave it behind), the attempt is counted *before* the work (a file that crashes the worker can't loop), and saving replaces all passages of the file in one transaction.

**The database and the queue can't be written together.** The file is committed first and queued after. If queueing fails, the file is marked failed and the user is told. If the message is lost later, a sweep finds files that have been waiting too long; it runs at worker start and when a status is read, because on Vercel no worker ever starts.

**Video.** The worker sends the file to Google, asks once for a timeline (start, end, spoken, on screen, seen) at one picture a second, deletes it there, and stores every moment as a passage with seconds in place of pages. Code drops times that can't be, asks once more if the reply is unusable or too coarse, and fails with a reason otherwise. The length is read from the file's header, so no video program is installed. Sources say that the words are an AI's, and the player waits at the cited second, so a reader can check.

How I chose this: I measured the true scenes of three clips first (30 to 35 s, two of them real ads) and set the rule before each test.

| Question | Result |
| --- | --- |
| One or four pictures a second? | One. Four cost 3.1 times the input tokens, found nothing more, and in 3 of 3 runs replaced the spoken opening by the title on screen |
| Speech first, in a request of its own? | Better words on the two clips I tuned on. On a third, unseen one it lost the last sentence in 2 of 2 runs, so no |
| Whisper and sampled pictures? | Not chosen: a 464 MB model, up to 982 MB of memory, and speech and pictures to line up. The first thing I would add if exact words mattered |
| Open models? | The nearest one to Gemini, [Qwen3-Omni](https://github.com/QwenLM/Qwen3-Omni), lists 88.5 GB of GPU memory for a 30 s video. A reviewer can't run that |
| How good is it? | Nearly all scenes found, at most 1.5 s off on these clips. Large text right, the opening line right in all runs at one picture a second, apart from "the" for "a" in one clip |
| Where is it weak? | See [limitations](#known-limitations) |

Also tried, one run each: 3 minutes (41 moments in one request), a silent clip (says so, invents nothing), and orders written on the screen (reported, not followed).

**One answer at a time per chat,** across servers: a session-level advisory lock, tried and not waited for. It lasts a whole turn, so it has connections outside the pool. With pooled ones, 16 turns at once took every connection and waited for each other: 7 of them failed after 33 s. Limits use a transaction-level lock around count and insert; without it, six questions at the same moment all passed a limit of two.

**Streaming a ReAct agent.** Text before a tool call is not the answer, and that is known only when the call arrives. The first 120 characters of each reply are held back; if a call still follows later, a `reset` event takes the text back. Citations are cleaned by a small state machine that buffers only inside an open bracket. The turn runs as its own task, so a closed browser, a time limit and a lost database all end in the same place: saved, unlocked, last event sent.

**Memory.** The checkpoint keeps every message. What the model *sees* is worked out per call: recent turns whole, older ones as question and answer, then a rolling summary in the agent's state. Sources and ranked ads travel as tool artifacts in the saved messages, so "those five" and earlier citations survive both shortening and a restart. A question carries the names of the files sent with it, so "this video" or "how about now?" mean the right file; all files of a chat stay readable in later questions. The summary is sent as data in a user message, not in the system prompt, because it contains words of users and files. A file that is removed is also hidden from saved tool results.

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

**"Not covered" takes two steps.** Passages below a similarity of 0.61 are dropped, and the model must then judge whether the rest answers the question. On the short notes of two videos the same cutoff found 14 of 15 covered topics and dropped 11 of 12 uncovered ones. A cutoff alone can't decide: in my test, covered questions scored from 0.65, but uncovered ones up to 0.69 (25 questions, two files).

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

Twelve questions in [dataset.yaml](backend/app/resources/evaluation/dataset.yaml): the brief's seven and similar ones, over data, documents, both, a follow-up, a refusal, an unknown ad and a video. For the video, the times in the answer are compared with the scenes measured from its frames, and a time that no source has is a failure. Expected values are worked out from the database by separate SQL at run time, so they don't repeat a mistake of the app's own queries. Code checks first (ads, order, numbers, citations, refusal). Where wording matters, a model then grades against a written reference.

**Last run (1 December 2026): 10 of 10**, median 7.1 s per question, **two skipped**. Results: [reports/evaluation.json](reports/evaluation.json). The two video questions (E11, E12) have not been run in the evaluation, only by hand. They belong to a sample ad that is not in this repository; without it they are skipped, and the run says so. With Langfuse keys, a run also appears there as an experiment.

A dozen questions show that the main paths work, not that rare mistakes don't happen. The judge is the same model as the assistant; given seven wrong answers it scored all of them 0.

**Tests:** 464 backend tests on a real Postgres with a scripted model, so they need no key, and 50 for the page's logic. [CI](.github/workflows/ci.yml) runs both, and lint, on every push to `main` and on every pull request.

## Cost

At paid prices, from the evaluation above. The free plan charges nothing.

| | Cost |
| --- | --- |
| Question, median | $0.0046 |
| Question, average (range) | $0.0061 ($0.0015 to $0.0171) |
| Upload of `brand_guide.pdf` (4 pages) | about $0.0001 |
| Largest file accepted (250 passages) | about $0.02 |
| Upload of a 30 s video | $0.002 to $0.004, read back from the trace for one: $0.0021 |
| A question about a 30 s video | $0.005 to $0.011 |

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
| Video that is damaged, only sound, too long, too large, or refused by Gemini | A message for each |
| A video that the browser can't load or play | A message, and a way to retry or open it |

## Security and privacy

- **Keys** are only on the server, in environment variables. The Git history was scanned with gitleaks.
- **Access:** a chat can be used only with the random id of the browser that started it. One check covers all addresses of a chat, and a test tries each of them as a stranger. This is not a login: whoever copies the id has the chats.
- **Prompt injection:** text from files, also what is said or written in a video, reaches the model inside marked blocks, as data. The tools only read. Pictures in model output are never loaded, because their address could carry chat text to a stranger.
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
| **"Where in it the information came from"** | The page of a PDF, the line of a text file, the seconds of a video, and the exact words (for a video, the AI's notes) | Text files have no pages |
| **Whose data it is** | The 40 made-up ads are shared by everybody; chats and files belong to the browser that created them | The brief lists separating users as optional |
| **Size of a file** | Documents up to 10 MB and videos up to 50 MB and 3 minutes locally; 4 MB for both on the live site | Vercel refuses requests over 4.5 MB |

## Known limitations

- **Code does not check the numbers in the text.** SQL calculates them and the tools return them, but the model types them into its answer, so it could copy one wrongly. Against that, the rows and formulas are shown under the answer, and the evaluation compares the numbers with the database in four of its questions. The fix is under [Another week](#real-data-safely).
- Ads are shared, and there are no accounts.
- 500 free chat requests a day for our model, and 15 a minute; a question takes 2 to 5. Our own limit counts questions, so Google's can come first.
- "Not covered" questions can take several searches (up to 6 seen).
- **Keyword search can't rescue a passage on its own.** Search by keyword and by meaning each return up to 20 candidates, but every candidate below a similarity of 0.61 is then dropped. A passage with the exact word, such as a product code, is lost if its meaning is far from the question. I also have not measured how much each of the two searches contributes.
- No text recognition for scans, no tables or columns, no virus scan. Heading rules can be wrong for unusual layouts. Very long files can fail on the free embedding quota.
- **A video's words are an AI's notes, not quotes.** What goes wrong there has [its own list](#video-what-goes-wrong).
- The live ads were seeded on 1 December 2026; "last month" will be empty from January until they are seeded again.
- **Three packages import each other.** `chat` calls `uploads` to delete files, `uploads` calls `ingestion` to process them, and that order is right. But `ingestion` reads tables that live in `uploads` and `chat`, and `uploads` takes the access check from `chat`, which closes the circle. I would move these tables and the check into one module below all three. Then imports go one way: `chat` → `uploads` → `ingestion` → tables.

### Video: what goes wrong

Everything here was seen while testing three ads (30 to 35 s, two of them real) and four clips made to be difficult. The protection is the same for all of it: the sources say "AI notes", and the player waits at the cited second.

**Hearing**

| Shortcoming | Example | What helps |
| --- | --- | --- |
| Words are taken from the screen instead of the sound | The voice says "Two blankets **and** still cold" (checked by ear), the notes mostly say "Two blankets. Still cold.", as on the screen | A larger model got it right in its one run. Speech-to-text beside Gemini would be the real fix |
| Single words are misheard | "388" for "3.88", "on carpet" for "Allen Carpet". A short word before "Thank you", probably "Mint?", became "Think of" or "Mm"; by ear it was unclear too | Play the moment |
| A sentence is cut in two at a scene change | "This is Mrs. Charles Jackson, having" in one moment, the rest in the next | The agent reads all moments together |

**Seeing**

| Shortcoming | Example | What helps |
| --- | --- | --- |
| Very short text is missed | A "NEW" badge of 0.3 s: missed in every run, also at four pictures a second | Nothing I tried |
| Fast cuts are missed | A word every 0.5 s: every other one was seen | More pictures a second cost three times the tokens and made the hearing worse |
| Small text in the background is often missed | A sign "AREA RUGS" was found in some runs only | High resolution found it, but brought new mistakes |
| Single details are wrong or made up | "tea" for coffee, "closing" for opening a compact, once a mirror that I can't see | Play the moment |

**Times and passages**

| Shortcoming | Example | What helps |
| --- | --- | --- |
| Times are whole seconds and can be off | Up to 1.5 s in my clips | The player starts close enough to check |
| The same video is described differently every time | 9 to 15 moments for one 31 s ad | Citations point to times, not to numbers of moments |
| A moment can be too long to be a useful source | Once 18 s of speech in one moment | Now asked for once more; if the second description is no better, it is kept |
| What the notes miss can't be asked later | The agent reads the notes and never sees the video again | Remove the file and upload it again |
| Uploading a ready video again changes nothing | The same file is stored once | Remove it from every chat first |

**Answers**

| Shortcoming | Example | What helps |
| --- | --- | --- |
| Some answers are vaguer than the notes, or have no exact words to mark | "The advertisement promotes a carpet sale", without the words | Open the source |
| A comparison can be a list only | In one of three runs the hooks stood next to each other, without a comparison | Ask again |

**Limits and what is not known**

- MP4 and MOV, up to 3 minutes. On the live site 4 MB, which is about 30 s in good quality.
- One provider. In one round of tests Gemini refused 4 of 24 requests as overloaded; the job waits and tries again. Describing a video needs a Gemini key, whichever provider answers in chat.
- The whole video goes to Google. It is sent without its name and deleted there afterwards, but on the free plan Google may use it.
- The page loads the whole video before it plays. Files with other codecs than H.264, such as HEVC, were not tested.
- Not tested: Urdu or any language but English, many real ads, accents, loud music over speech, Safari and Firefox.
- Few words were checked by ear, and most clips were run two or three times. This shows the kinds of mistakes, not how often they happen.
- The two video questions were asked by hand, not in the evaluation; their sample ad is not in this repository (see [Evaluation](#evaluation)).

## Another week

Nothing in this section is built. This is what I would work on with another week, starting at the top.

Today the app answers questions. A marketing team has to make decisions: which ad to stop, what to make next, whether it may go out, and whether it worked. The plan follows those four.

Only the HubSpot figure has a source. The rest is my reading of the brief and of what the app could not answer, to be checked with users.

| What hurts a marketing team | What the app does today | What is missing |
| --- | --- | --- |
| Results sit in several tools, and proving return is hard (the number one challenge in [HubSpot's 2026 survey](https://blog.hubspot.com/marketing/hubspot-blog-marketing-industry-trends-report), named by 33%) | One table, totals per ad | Daily results from the ad platforms |
| A good ad wears out, and nobody notices for days | Shows the totals if asked | Trends, and telling someone without being asked |
| Brand rules are in a PDF, and checking is slow and differs by person | Checks hooks of ads that already ran, with the rule quoted | Checking a draft **before** it costs money, with an approval |
| What was learned stays in one person's head | Keeps each chat | A memory of the team, and what worked across campaigns |
| The same report is written by hand every week | Answers and copies text | Scheduled reports that can be checked |
| Teams here write in Urdu, Roman Urdu and English | Answers in the language of the question; keyword search is English | Search and rule checks in all three |

### Real data, safely

| Feature | What it changes for the user | How |
| --- | --- | --- |
| **Daily results** | "ROAS last month" means what was earned last month. Trends and week against week become possible | One row per ad and day. CSV import first, then Meta's [Insights API](https://developers.facebook.com/documentation/ads-commerce/graph-api/reference/adgroup/insights), which returns results per day with `time_increment`. The same typed queries on top |
| **Workspaces and login** | A team sees its own ads, files and chats, and can share them | OIDC, roles, a workspace id on every row, Row-Level Security as the second barrier |
| **Checked numbers** | A number in an answer can be trusted without opening the panel | Every number in the text is matched with the tool results of the turn; a mismatch is fixed or marked |
| **Charts and ad cards** | A ranking is seen, not read | Drawn from the rows the tools already return, so a chart can't disagree with the answer |

### From answers to decisions

| Feature | What it changes for the user | How |
| --- | --- | --- |
| **Early warning** | "AD-0017: CTR is falling and cost per purchase is rising against its own last two weeks." Stop or refresh it before the budget is gone | Thresholds in SQL against the ad's own history, not a model's opinion. The model only explains. Each warning links to its rows and can be dismissed with a reason |
| **Weekly brief** | Monday morning: what changed, what to look at, in email or Slack | A saved question on a schedule, through the same agent and the same checks |
| **Saved questions and boards** | No retyping; a team shares one view | A turn's tool calls are stored, and run again without the model |
| **Next questions** | A new user knows what to ask | Suggested from the tools' real abilities and the workspace's data |
| **Feedback** | "This is wrong" does something | It stores the trace and becomes a candidate for the evaluation set |

### Better ads, before they run

| Feature | What it changes for the user | How |
| --- | --- | --- |
| **Pre-launch check** | Upload a draft (text, image, video) and get a verdict rule by rule, with the rule quoted | The guide is turned into a checklist once and **a person confirms it**. Countable rules (words, emoji, capitals, banned words) are then code, only the rest is judged by the model |
| **Approval** | A reviewer approves, rejects or makes an exception, and it is on record | States, roles and an audit log. The model can't approve |
| **Exact words in videos** | Quotes that can be trusted, in Urdu too | Speech-to-text beside Gemini, compared with words written down by people. A larger model is one setting (`GEMINI_VIDEO_MODEL`) |
| **What works** | "Do question hooks beat commands for us?" | Ads are tagged (hook type, opening, CTA), compared in SQL, with the number of ads shown and a warning when it is too small to say |
| **Drafts from your own winners** | Ten hooks to start from, not an empty page | Based on the team's best ads and the brief, checked by the same rules before anyone sees them, always marked as drafts |

### A team's tool

| Feature | What it changes for the user | How |
| --- | --- | --- |
| **Team memory** | "We never discount the Loyalty Club" is said once | LangGraph's [store](https://docs.langchain.com/oss/python/langgraph/add-memory), one namespace per workspace. Visible, editable and deletable. Never numbers (they go stale) and never text from files (a hidden instruction would last) |
| **More channels** | Google and TikTok next to Meta | One connector interface and one schema. Currencies, time zones and attribution windows are shown, because platforms count differently |
| **Urdu and Roman Urdu** | Brand checks and search in the language of the ad | Measured on a labelled set in each language before it is offered |
| **Where they work** | Ask in Slack; use the tools from other assistants | The same six tools behind an MCP server, with the same access checks |
| **Test planning** | "How long until this test tells us something?" | Sample size and duration calculated in code |

### What must grow underneath

- **Evaluation that can stop a release:** 50 to 100 questions from real use, a judge from another provider calibrated against people, several runs, cost and p95 time beside the pass rate.
- **Retrieval by numbers:** recall@k and nDCG on real guides for keyword, meaning, both, BM25 and a reranker.
- **Models:** a small one for look-ups, a larger one for rule checks, a second provider as fallback. Chosen by the evaluation.
- **Operations:** alerts on errors, p95 and queue age, cost per workspace with a budget, a load test, browser tests in CI.
- **Safety:** hostile files in CI, a content security policy, retention and complete deletion.

### How I would know it works

Time from question to decision. Rule breaks found before launch, and false alarms. Warnings acted on against warnings dismissed. Share of weekly reports sent without editing. Cost per workspace. I would watch five users first, and change the order if they disagree with it.

### What I would not build

- **Changing budgets or publishing by itself.** It may propose; a person decides.
- **Predicting the ROAS of a new ad** from a few dozen old ones. The data can't carry it.
- **Attribution by a language model.** That needs statistics and experiments.
