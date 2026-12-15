# Hugin

A unified TUI tool for managing Hugo blog posts — tags, summaries, internal links, and editing — powered by LLMs and semantic embeddings.

## Why the name?

In Norse mythology, **Hugin** (*huginn*, "thought") is one of Odin's two ravens that flies over the world gathering knowledge. The name echoes **Hugo**, the static site generator it was built for.

---

## What it does

- **Tag generation** — LLM suggests tags, preferring reuse from your existing tag pool. New tags are marked with a sparkle emoji.
- **Summary generation** — LLM writes meta descriptions with personality, not generic SEO filler. Auto-retries if too long.
- **Internal link discovery** — Finds posts that could link to the selected post using semantic similarity (no LLM needed).
- **Outgoing link suggestions** — Embedding + tag matching finds candidates; LLM reranks, then chooses the verbatim anchor text in the body from each candidate's link profile (its keywords). A link profile is built lazily per post and is the only description of a target the LLM sees.
- **Direct post picker** — Manually select any post and let the LLM find a natural anchor for it.
- **Amazon affiliate links** — Scans your affiliates dictionary and inserts matching links with one keystroke.
- **Researched drafts** — Optionally search the web before `h`/`R` write a draft: Hugin reads the top pages, the engine writes a brief with sourced facts and an outline, and you edit it before the writer uses it.
- **Topic suggestions** — LLM suggests new post ideas that complement the current one.
- **News → post ideas** — Search Google News for a topic, let the LLM generate post ideas from the headlines, and create draft `.md` files with a category, frontmatter, and a source comment block — in one keystroke.
- **Built-in editor** — Edit frontmatter fields and post body directly in the TUI, with raw mode for full-file editing. Atomic saves.
- **New post creation** — Create a blank post with minimal frontmatter, opens straight into the editor.
- **Inline search** — Press `/` to filter the post list in real-time by title or filename. `Enter`/`Escape` restores the full list.
- **Tag management** — Audit, rename, merge, and delete tags across your entire blog.
- **Git sync** — Commit local changes, pull with rebase, and push, directly from the TUI.
- **Copy to clipboard** — One-click button to copy the full `.md` file (frontmatter + body) to the clipboard.
- **Human in the loop** — Every suggestion goes through a TUI review before touching your files.

---

## Usage

```bash
hugin                           # Scan posts in current directory
hugin ~/blog/content/posts      # Scan a specific directory
hugin --batch 20                # Limit to 20 most recent posts
hugin --report                  # Stats only, no LLM
hugin --engine groq             # Use a specific engine
hugin --model gpt-4o            # Override model
hugin -c                        # Clear embedding cache before starting
```

### Batch link-profile generation

```bash
hugin-profiles ~/blog/content/posts             # Generate link profiles for all posts
hugin-profiles ~/blog/content/posts --force     # Regenerate even if profiles already exist
hugin-profiles ~/blog/content/posts --reset     # Delete all profiles and regenerate from scratch
hugin-profiles ~/blog/content/posts --drafts    # Include draft posts
hugin-profiles ~/blog/content/posts --engine groq   # instead of the [tasks] profile engine
```

`hugin-profiles` generates LLM link profiles for every post in a directory and saves them to the keyword cache. Each new profile is also written into the post's `keywords` field. Runs incrementally — already-profiled posts are skipped unless `--force` or `--reset` is given. `--reset` deletes the entire keyword cache before running. Interrupted runs can be safely resumed.

---

### Version

The main screen shows the running version next to the logo, and `hugin --version` prints it: `build 259 · 0f7ec97 · 2026-11-11`. The build number is the commit count of the checkout Hugin runs from, so a higher number is a newer Hugin; the short hash and date identify the commit (compare with `git log -1` in the repository). "local changes" means the checkout has uncommitted edits. The version is read when Hugin starts: after a `git pull`, restart Hugin to run the new code. It is also written to `~/.hugin/hugin.log` at each start.

## Keybindings

Press `?` at any time on the main screen for a modal listing every keybinding below, including the ones no longer shown in the footer.

| Key | Action |
|---|---|
| `?` | Show all keybindings (hidden ones included) |
| `t` | Generate tags with LLM |
| `k` | Copy the post's link profile into `keywords` (hidden taxonomy for related posts; no LLM call). Replaces the current keywords |
| `s` | Generate summary with LLM |
| `i` | Find incoming link candidates (embedding only) |
| `o` | Generate outgoing link suggestions (embedding + LLM) |
| `e` | Open built-in editor. `draft`, `toc` and `factcheck` are checkboxes on one line; an unchecked flag the post never had is not written (omission means false) |
| `E` | Open the post in `$HUGIN_EDITOR`, or `$EDITOR` when that is unset (suspends Hugin, reloads the post on return). For a GUI editor that must be quit to return: `export HUGIN_EDITOR='open -W -n -a Typora'`. Images the editor left in `~/Pictures/typora-inbox` are moved into the blog (see below) |
| `I` | List the post's `[img]` placeholders; Enter copies a description for ChatGPT or Midjourney (see below) |
| `p` | Create new post |
| `g` | Sync repository with GitHub (commit + pull --rebase + push). First removes the `prompt` field (the request an LLM draft was written from) from every post that is not a draft, `refactor_of` once the original it names is deleted and `merged_from` once every post it lists is (`X` uses them to suggest a redirect), asks to remove `[img]` placeholders left in published posts (drafts keep theirs), then moves inbox images of any post into the blog, so no link to this Mac is committed. The confirmation lists what will be committed. Never prompts for credentials, times out instead of hanging, refuses new files that look like secrets (`.env`, `*.pem`, `*.key`…) and leaves a rebase/merge you started untouched |
| `/` | Inline search — filter post list by title or filename |
| `Ctrl+P` | Change Textual theme (persists across sessions) |
| `Escape` | Go back / cancel LLM call in progress |
| `q` | Quit |

Hidden from the footer to keep it uncluttered, but still active — press `?` to see this list in the app:

| Key | Action |
|---|---|
| `d` | Pick a post directly and insert link (the filter matches words of the title or file name in any order, accents optional) |
| `z` | Insert Amazon affiliate link |
| `Z` | Edit the affiliate links dictionary |
| `l` | List existing links (select to remove) |
| `b` | Check for broken links |
| `u` | Suggest new post topics (LLM; the 5 most similar existing titles go along so it avoids them) |
| `w` | News → post ideas (search Google News, generate drafts) |
| `n` | Select engine and model (`t` there: engine per task) |
| `m` | Open tag manager |
| `c` | Clear embedding cache and restart |
| `r` | Manage URL redirects (`_redirects` file) |
| `X` | Delete the current post (with confirmation; the file is moved to `~/.hugin/trash/`, not erased). Then offers a redirect from its URL; when a draft refactored from it exists (`refactor_of`), that draft comes preselected. The redirect is optional ("No redirect" is the default otherwise; Ctrl+S confirms, Esc skips), and is not offered for drafts, which were never published |
| `,` (comma) | Project settings |
| `O` | Sort the post list, newest first, cycling: default (drafts first, then published date) → published date (`date`) → last modified (`lastmod`). The grid shows both dates; the selected post stays selected |

### Tag manager keybindings

| Key | Action |
|---|---|
| `a` | AutoMerge — find similar tags by fuzzy match and merge them into the selected tag |
| `m` | Merge — manually pick which tags to merge into the selected tag |
| `r` | Rename the selected tag |
| `d` | Delete the selected tag (with confirmation) |
| `q` / `Escape` | Back to main screen |

### Editor keybindings

| Key | Action |
|---|---|
| `Ctrl+S` | Save (atomic write) |
| `Ctrl+R` | Toggle raw mode (edit full file as plain text) |
| `Ctrl+E` | Strip all emojis from body |
| `Ctrl+L` | Convert HTML links (`<a href="...">`) to Markdown links |
| `Escape` | Back (confirms if unsaved changes) |
| `Tab` | Navigate between fields |
| `Ctrl+A` | Select all the text of a text box (every text box in Hugin, not only the editor) |

---

## How it works

### Tags & Summaries

The LLM receives the post content and existing tag pool, and suggests tags and summaries. You review each suggestion with checkboxes before applying.

### Keywords (`k`)

A separate, hidden taxonomy (`keywords` front matter field) used only to feed the blog's "related posts" algorithm — never shown to readers, no listing page. Unlike tags (the specific subject) or categories (the broad bucket), a keyword captures the underlying theme connecting posts that don't necessarily share a tag.

Keywords are the post's **link profile** (the link profile described under outgoing links), copied as they are: `k` writes the profile's terms into the `keywords` field and makes no LLM call. A post without a profile gets a warning; press `o` to build one first.

On startup, Hugin fills in every post that has no `keywords` field and already has a link profile, in a single local commit (not pushed). A post whose `keywords` field is present, even empty, is left alone.

### Internal Links

**Embedding index** (local, no LLM) — On first run, Hugin downloads a multilingual sentence-transformers model (`paraphrase-multilingual-MiniLM-L12-v2`, ~500 MB, one time) and builds an embedding index of all posts. Each post is represented by title + description + tags + headings + body paragraphs. The index is cached in `~/.hugin/embeddings/`. Draft posts are excluded.

**Incoming (`i`)** — Pure cosine similarity search. Shows which posts are most related to the selected one. Clickable links navigate to the post in the list.

**Outgoing (`o`)** — Multi-stage pipeline:

1. **Link profile** (lazy, one LLM call per post, cached) — On the first run for a post, the LLM extracts 10–15 focused keywords describing the post's topics. The profile is visible in the detail panel and used to improve similarity matching. Profiles are stored in a separate `_kw.json` file that survives embedding cache clears. Pressing `o` always regenerates the profile for the current post, from the file as it is on disk (edits made in another editor while Hugin is open are picked up), and writes the new profile into the post's `keywords` field, which Hugo's related posts read.

2. **Candidate search** — Two pools are merged: semantic similarity (top 4× candidates) and tag-based candidates (posts sharing ≥2 tags, ranked by IDF-weighted overlap). Pools are deduplicated and ranked by score, which includes cosine similarity + mention boost (slug keywords found in body) + tag IDF boost.

3. **LLM reranking** — The LLM filters the merged pool to genuinely related posts, judging each candidate by its link profile (keywords). It runs in inclusive mode — borderline candidates are kept for human review. A minimum of 3 candidates always passes through regardless of the LLM response.

4. **LLM anchor finding** — The LLM chooses, for each candidate, a verbatim phrase in the post body that names one of the candidate's keywords. Candidates without a link profile are skipped (generate their profiles with `hugin-profiles`). Each anchor is validated: must exist exactly in the text, not inside a heading/code/existing link, not in a paragraph already at its link limit. A phrase that does not exist is asked again once, with the keywords.

**Apply** — Checked suggestions are inserted as Markdown links. The post's embedding is recomputed and the cache updated.

### News → Post Ideas (`w`)

Press `w` to open the news ideas screen:

1. Enter a search term (e.g. `cats`, `kubernetes`, `finanças`).
2. Hugin fetches the top 25 headlines from Google News RSS (language and region follow the query — no geo-restriction).
3. The LLM generates up to 8 post ideas inspired by the headlines. Each idea has a title, a 1–2 sentence description, and a category automatically matched to your blog's existing categories (read from `.pages.yml` if present).
4. Review the ideas with checkboxes. Press `Ctrl+S` or "Create drafts" to write the selected posts as `.md` files.

Each draft is created with:
- Frontmatter: `title`, `date`, `categories`, `draft: true`
- A comment block in the body with the idea description, the search query, and the related headlines

### Inline Search (`/`)

Press `/` from the main screen to activate the post filter. Start typing — the list updates in real-time, matching against title and filename. Press `Enter` or `Escape` to restore the full list with the cursor on the last selected post.

### Editor

Press `e` to open a full-screen editor. Frontmatter fields (title, date, slug, description, etc.) are individual inputs; the body is a Markdown TextArea limited to 80 columns.

Press `Ctrl+R` to toggle **raw mode**: the entire file is shown as plain text in a single TextArea. Useful for pasting LLM-generated frontmatter. When switching back to structured mode, `title` and `description` values are automatically quoted to prevent YAML parse errors. Saves are atomic (temp file + rename).

### Image placeholders (`[img]`)

Drafts written or refactored by the LLM (`h`, `R`) mark spots for an optional illustration with a placeholder on its own line:

```
[img]A British Shorthair cat on the lap of a smiling girl, warm afternoon light, shallow depth of field. Aspect ratio 16:9.[/img]
```

The description is always in English, written as a prompt for an image generator. Press `I` to list a post's placeholders and copy one, generate the image, put it in the post and delete the placeholder. Hugo would show a forgotten placeholder as text, so `g` asks to remove the ones left in published posts before syncing; declining cancels the sync. Drafts keep theirs. Placeholders inside code (fences or inline code) are left alone. The instruction is the "Draft · image placeholders" prompt, editable per blog.

### Git Sync

On startup, Hugin:
1. Commits any local changes (`git add -A && git commit`)
2. Pushes to remote — exits with a fix suggestion if push fails
3. Pulls with rebase — exits with a stash suggestion if there are conflicts

During a session, press `g` to sync manually. The same flow runs: commit → pull --rebase → push. Before the confirmation, a warning lists image problems in the published posts being committed (see Minimum image width). If the pull brings new commits from remote, the app reloads the post list and rebuilds the embedding index automatically.

---

## Configuration

### Engines (`~/.hugin/engines.toml`)

The file is global: every blog uses the same engines. It is created on first run with a few examples. Each section defines an engine.

**HTTP engines.** Any OpenAI-compatible endpoint works:

```toml
[groq]
url = "https://api.groq.com/openai/v1"
model = "llama-3.3-70b-versatile"
timeout = 30          # seconds; 30 when left out

[lmstudio]
url = "http://192.168.3.36:1234/v1"
model = "google/gemma-4-26b-a4b"
timeout = 300
```

API keys live in the Jano vault (`secrets-resolver`), never in this file: Hugin reads `<engine id>.api_key` (set it with `set-secret groq.api_key`), or the path given in an optional `secret = "..."` field, so several engines can share one key. Engines on localhost or a private network work without a key. The system prompt goes as a block marked for prompt caching; a provider that refuses that field (Cerebras does) gets it again as plain text, and from then on.

**Antigravity CLI.** An engine with `transport = "agy"` sends each prompt through the installed, logged-in `agy` instead of an HTTP API, so it runs on your Google subscription. It needs no url and no key, and its timeout defaults to 300 seconds (each call starts an agent):

```toml
[gemini-sub]
transport = "agy"
model = "gemini-4-neon-medium"
```

**Picking the engine.** `n` in the TUI picks the engine and model (the choice is remembered in `~/.hugin/last_engine.json`); `--engine` and `--model` do the same on the command line.

**One engine per task.** By default the engine picked with `n` does everything. A `[tasks]` table sends chosen tasks to their own engine, so cheap, repetitive work can go to a fast free engine while writing and judging stay on the strong one:

```toml
[tasks]
tags    = "gemini"
summary = "gemini"
profile = "gemini"
```

| Task | What it does |
|---|---|
| `tags` | Tag suggestions (`t`) |
| `summary` | Post summary (`s`) |
| `profile` | Link profile (keywords) of a post, in `o` and `hugin-profiles` |
| `rerank` | Ranking of link candidates (`o`) |
| `anchors` | Anchor phrases for links (`o`, `d`) |
| `suggest` | Post ideas from a post |
| `news` | News ideas |
| `category` | Category of a new draft |
| `research` | Search query, brief and follow-up of the web research |
| `writer` | Draft writer (`h`, `R`) |
| `claims` | Claims listed by the fact check |
| `verdicts` | Verdicts of the fact check |
| `verify` | Check and fixes of a draft before saving |

A task left out uses the engine picked with `n`; a routed task ignores `n`. To edit the table without opening the file, press `n` and then `t` (Engine per task): Enter picks the engine for the task under the cursor, Del sends it back to the `n` engine, `s` saves. Only the `[tasks]` table is rewritten; the rest of the file and its comments stay as they are.

The engine label in the TUI lists the routed tasks, and the draft screens name the engine that actually writes, checks or weighs. A routed engine keeps its own model and timeout (the writer and the check still get at least 300 s). An unknown task, an engine name not in the file or an engine without a key fails that task with a message saying so. `hugin-profiles` follows `profile` unless `--engine` is given. Edits to the file take effect without restarting.

Press `h` (hidden; listed under `?`) to have the writer engine (the `writer` task, else the engine selected with `n`) write a new post: describe it in the prompt box, Ctrl+S sends it together with 7 published posts as writing samples (the 3 latest and the 4 semantically closest to your prompt (a random sample is available by setting `N_RANDOM = 1`); with fewer than 7 published posts it just warns; the counts are `N_RECENT`/`N_SIMILAR`/`N_RANDOM` in `drafting.py`). On a multi-author blog the prompt box has an Author selector (defaults to the author of the post under the cursor), and only that author's posts are samples. The author's profile (the voice to write in, kept in the project settings) goes along when its box is checked; with too few samples, the profile alone is sent, and the answer is saved as a new `draft: true` post. A notification says which engine wrote the draft; the category is picked by the `category` engine (else the one picked with `n`). If it fails, an empty draft keeps your prompt in its frontmatter.

Press `R` (hidden; listed under `?`) on a post to rewrite it: same prompt box, engine, author selector and profile as `h`, but the post goes along. The author defaults to the original's, and changing it makes the rewrite that author's post as the text to rewrite, with 6 other published posts as samples (the 2 latest, the 2 closest to your prompt and the 2 closest to the original; counts are `R_N_*` in `drafting.py`). The result is a new draft on top of the list whose frontmatter has `refactor_of: <original filename>` (plus the usual `prompt`), and it inherits the original's category, cover image (whichever of `thumbnail`, `image`, `cover`, `featured_image` or `featureImage` it uses) and `translationKey` (the category is only picked by the engine when the original has none). Posts with `refactor_of` show a "Go to original" button next to "Copy .md to clipboard". Before saving a draft, Hugin checks it and, when something turns up, lists it and asks whether to save the draft or discard it. For a refactor, a plain text comparison lists images and external links that went missing, and a text under 60% of the original's length (a sign of lost content: length is a guide, not a goal). For every draft, external links that come neither from the original nor from the research sources are listed as unknown (an invented URL is a common LLM error). When the draft has references (the original of a refactor, an approved brief or fact check), a second call to the engine lists factual statements none of them supports, statements against an approved fact-check decision, and facts attributed to a source whose text does not contain them; if that call fails, the list says the check was not done. Precise figures (statistics, percentages, counts, dates, records, studies, quotes) need a reference other than the original, whose own figures may be invented: the writer is told so, a claim the fact check left unconfirmed loses its figure, and every draft, a plain new post included, is checked for unsourced figures. Numbers of the draft found in no reference (a text match, no LLM) are pointed out to that check; it then rewrites those passages without the figure, or drops them. That second pass is an LLM too and can miss problems: it narrows what to reread, it does not replace reading the draft. A refactor keeps the original's images and links to external sources only: links to your own posts and affiliate links are taken out before the engine sees the post (their text stays) and out of the answer, and a notification says how many to add back with `o`, `d` and `z`. Hugin never touches the original: keeping one, both or none is up to you.

**Merging posts with `R`.** In the refactor box, **Merge with posts…** opens a post picker: type words of the title or file name, in any order and with or without accents (`vet visiting` finds "Visiting the vet"), Space checks a post, and checked posts stay listed while you filter for the next one; Enter in the filter confirms (confirming with nothing checked turns the refactor back into a plain one). The heading becomes "Merge — <post> + N posts". The post under the cursor stays the main one: it gives the new draft its category, cover and `translationKey`, and `refactor_of` names it; `merged_from` lists the others. The engine gets every post as an original, with the merge rules (combine instead of summarizing, say each thing once, the newest version wins when they disagree, keep every image and source link). Merged posts are never writing samples. The checks run against all of them: images and external links missing from any of them are reported, and a merge under 60% of the longest post is reported as possibly missing content. With the fact check on, the claims of every merged post are checked. Deleting any of the merged posts with `X` offers the merge as the redirect target, and `g` takes `merged_from` out of the published post once none of the posts it lists is left.

**What every draft is told and checked for.** Besides the blog's editorial rules, every draft of `h` and `R` is asked to: give a title and a description that say plainly what the post delivers (no clickbait or suspense); answer the title's question in the first paragraph; say each thing once (no filler); the length asked for in `h`, and the original's in `R`, is a guide the topic may go under or over, never a target to pad or cut to; never credit "studies" or "experts" without naming and linking them; date and source information that ages (prices, laws, records, "this year"); state opinions as opinions; and, on health, give no medication dose or treatment protocol, send emergencies to the vet or doctor, and call something safe only with a reference. Image placeholders describe the traits that identify the subject (a breed's ears, coat, colors and eyes) and never ask for a realistic picture of a real event, person or place. The check after writing also looks for vague attributions ("studies show") and health risks, even in a plain new post. In a refactor or merge, the external links kept from the originals are opened: a page that is gone (404, 410, no server) is listed for you, and the text of the readable ones goes to the check, so a fact credited to a link must be on that page. In the `h` box, "Already on the blog?" lists the 3 posts closest to your prompt (drafts included) as you type, so a topic is not written twice. `i`, `o` and `d` never offer a post that a refactor or merge replaces (named in another post's `refactor_of` or `merged_from`). `lastmod` moves only when a post's body or title changes: tags, description and flags (such as `factcheck`) leave it alone.

**Web research for `h` and `R`.** Check "Research the web first" in the prompt box to research the topic before writing (optionally type the search query; empty, the engine writes one from your prompt). Hugin searches the Brave Search API (top 5 results, region and language from the blog's language), reads up to 3 of the pages itself (failures are recorded, never passed off as read) and has the engine write a brief: search intent, recurring topics, readers' questions, gaps, facts with source numbers, and a proposed outline. The brief goes straight to the writer; check "Review the brief before writing" to open it first in an editor with the source list and each source's status (read, or snippet only and why), where citations to sources that do not exist are flagged and Ctrl+S sends your edited brief. A failed research always stops to ask. The writer keeps your voice, names and links the source of every fact it takes from the brief, and states general caveats at most once. In the review screen, "Write without research" drops the brief. The brief, query and sources behind each draft are kept in `~/.hugin/research/<draft name>.md`. Brave answers are cached on disk for 24 hours in `~/.hugin/cache/brave/` (same query, region, language and result count), so repeating a research or a fact check spends no quota and skips the one-second wait between searches; failed searches are not cached, and deleting the folder clears the cache. Needs a Brave Search key in the vault at `brave.search`; without it the box is disabled. Limits are `N_RESULTS` and `N_PAGES` in `research.py`.

**Fact check for `R`.** In a refactor the same box reads "Fact-check the original on the web first", and instead of a brief Hugin checks the post: the engine lists up to 12 factual claims of the original (history, numbers, health, records, prices, attributions), each with a search query, in English when a primary source is likelier there. Hugin searches every claim (one search per second, the Brave free plan's limit; a rate-limited search is retried once), reads the pages found (each URL once) and the engine weighs every claim against excerpts of its own sources: keep, correct (with the corrected claim), remove, or not confirmed. The decisions go straight to the writer, and a notification sums them up (all of them, with reasons and sources, are in the research log below); check "Review the decisions before writing" to see them first in a screen where decision and correction are editable. Only a failed check stops to ask whether to write without it. The writer applies the decisions: corrections and removals are applied with the source named and linked, and claims not confirmed (or not listed) stay as the original says them. The check behind each draft is kept in `~/.hugin/research/<draft name>.md`. Limits are `N_CLAIMS`, `CLAIM_RESULTS`, `CLAIM_PAGES` and `EXCERPT_CHARS` in `factcheck.py`.

### Link settings (`~/.hugin/links.toml`)

Global defaults for link management:

```toml
[links]
max_per_post      = 8    # hard ceiling on outgoing links per post
max_per_paragraph = 1    # maximum links per paragraph
words_per_link    = 300  # 1 link per N words (capped by max_per_post)
candidates        = 10   # embedding candidates to send to LLM
max_anchor_words  = 5    # max words in an anchor phrase
rerank_min_posts  = 50   # LLM reranking only on blogs with at least this many posts

[embeddings]
model = "paraphrase-multilingual-MiniLM-L12-v2"

[frontmatter]
summary_field = "description"  # frontmatter field used in embeddings
```

### Affiliate links (`~/.hugin/affiliates.toml`)

Maps keywords to affiliate URLs. Press `z` in the main screen to scan the current post and insert matching links automatically. Press `Z` (capital, hidden; listed under `?`) to open the editor: `a` adds, `e` or Enter edits, Delete removes (with confirmation), `c` copies the URL. The file keeps its comments; you can still edit it by hand.

```toml
"caixa de areia" = "https://amzn.to/abc123"
"arranhador" = "https://amzn.to/def456"
```

### Site settings (`hugin/config.toml` and `data/authors.toml`)

Per-site settings, editable via the `,` key in the TUI. They live at the Hugo site root, shared by every language folder, and each save is committed and pushed to the blog's repository. `data/authors.toml` is the author list (the first author is the default for posts without one); `hugin/config.toml` holds the rest, including the author profiles, which are private voice notes and are not published. Settings from the older `~/.hugin/projects/` location are copied in at startup.

```toml
[summary]
words = 25
style = "Write as if telling a friend — direct, with personality"

[links]
words_per_link = 0  # 0 = use global default
```

- **Summary words** — Target word count for generated summaries (5-50).
- **Summary style** — Tone instruction sent to the LLM. Free text.
- **Words per link** — Override link density per project. Lower = more links. 0 = use global default from `links.toml`.
- **Refactors and merges keep the original's address and date** (`[writing] keep_url = true`) — The draft of `R` gets the main original's `slug`, `url` and `date` instead of new ones (its file name gets a suffix while the original exists), so the post stays at its address and keeps its publication date. Deleting the original with `X` then offers no redirect: the new post already answers there.
- **Trusted sources / Excluded sources** (`[research] trusted = [...]`, `excluded = [...]`) — Domains for web research and fact checks (subdomains included; `https://www.` and paths are dropped). Results from excluded domains are never read nor cited; trusted ones are read first and marked as reliable to the engine. Either way, the brief marks evidence that rests only on other blogs, shops or forums as "(secondary)", the writer never bases a health claim on it, and the fact check keeps a claim only when a reliable source confirms it.
- **Minimum image width** (`[checks] min_image_width = 1200`) — `g` points out images narrower than this (featured image and body, files of the site read by their header: PNG, JPEG, GIF, WebP, AVIF) in the published posts it is about to commit. Markdown images with no alt text, or a file name as alt text, are always pointed out. It is a warning, not a block.
- **Prompts** — Every prompt Hugin sends to an LLM (tags, summary, links, news ideas, drafts, research, fact check, draft verification), editable per blog. Pick a prompt, edit it, and Save; edits to several prompts are kept while switching and saved together. Only prompts that differ from the built-in default are written, under `[prompts]`, so untouched ones keep following Hugin's updates; **Restore default** (or a blank text) drops an override. The built-in texts live in `src/hugin/prompts.py`.

  Templates are filled with Python's `str.format`: `{name}` is a placeholder Hugin fills in (the screen lists the available ones), and a literal brace is written doubled (`{{` and `}}`), as in JSON examples. Saving refuses an unknown placeholder or an unmatched brace, and warns when a placeholder of the default is left out. Prompts marked "sent as written" (the system prompts) are never formatted, so their braces are literal. A broken override edited by hand in the file falls back to the default and is logged.

  ```toml
  [prompts]
  "writer.request" = '''
  What I want:

  {request}'''
  ```

### Hugo URL inference

Hugin reads your Hugo config (`hugo.toml`, `config.toml`, or `config/_default/`) to resolve post URLs correctly. It supports:

- `permalinks` patterns with `:slug`, `:year`, `:month`, `:day`, `:section` tokens
- Frontmatter `url` field (used verbatim)
- Frontmatter `slug` field
- Filename-derived slugs (strips `YYYY-MM-DD-` date prefix)
- Multilingual content directories

### AI agent file handling

If your content directory contains `CLAUDE.md` or `AGENTS.md` (instruction files for AI coding agents), Hugin automatically:

- **Excludes them from the post list** — they never appear in the TUI or get processed as posts.
- **Adds them to Hugo's `ignoreFiles`** — on first run, Hugin finds your `hugo.toml` (or `config.yaml`) and appends anchored regex patterns (`^CLAUDE\.md$`, `^AGENTS\.md$`) to the `ignoreFiles` list so Hugo doesn't include them in the build. This is idempotent — repeated runs don't duplicate entries.

### Persistence

| File | Purpose |
|---|---|
| `~/.hugin/engines.toml` | Engine definitions |
| `~/.hugin/last_engine.json` | Last selected engine + model |
| `~/.hugin/theme.json` | Textual theme selection |
| `~/.hugin/links.toml` | Global link settings |
| `~/.hugin/affiliates.toml` | Affiliate link dictionary |
| `~/.hugin/projects/<hash>.toml` | Per-project settings |
| `~/.hugin/state/<hash>.json` | Processing state per directory (last post, timestamps) |
| `~/.hugin/hugin.log` | Tracebacks of errors the UI only shows in one line, plus full text of warning/error notifications and per-step timings of `o` (rotated at 1 MB) |
| `~/.hugin/trash/` | Posts deleted with `X` (restore by moving them back) |
| `~/.hugin/embeddings/<hash>.json` | Embedding cache per directory |
| `~/.hugin/embeddings/<hash>_kw.json` | Link-profile keywords per post (survives cache clears) |

---

## Installation

Requires Python 3.11+.

```bash
git clone https://github.com/janiosarmento/hugin.git
cd hugin
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

This installs the `hugin` command.

For global access, create a wrapper in a directory on your `$PATH`:

```bash
cat > ~/.local/bin/hugin << 'EOF'
#!/bin/sh
exec /path/to/hugin/.venv/bin/hugin "$@"
EOF

chmod +x ~/.local/bin/hugin
```

---

## Which models work best?

| Task | Recommendation | Why |
|---|---|---|
| **Tags** | Any instruction-following model | Simple task: read post, output JSON array |
| **Summaries** | Mid-size models (8B+) | Needs to write concise, natural prose |
| **Link anchors** | Instruction models, not reasoning | Must find verbatim text in the post body |
| **Reranking / link profile** | 32B+ models preferred | Better judgment on topical relevance |
| **Topic suggestions** | Mid-size models (8B+) | Needs to understand the post and suggest specific angles |

**Avoid reasoning models for link anchors** — they spend tokens "thinking" instead of finding text matches. Use Llama, Gemma, Qwen (with thinking disabled), or similar instruction-tuned models.

**For reranking and link profiles**, larger models (32B+) produce significantly better results. Local models via LM Studio work well on Apple Silicon with MLX.

---

## Known limitations

- **No recursive scanning** — Only reads `.md` files in the given directory.
- **No page bundles** — Posts organized as `my-post/index.md` are not detected.
- **YAML frontmatter only** — Posts with TOML frontmatter (`+++`) are skipped with a warning.
- **No headless mode** — Everything goes through the TUI.
- **Permalink token coverage** — Only `:slug`, `:year`, `:month`, `:day`, `:section` are supported.

## License

MIT

## Images pasted in an external editor

Set the editor to copy every inserted image to one folder, linked by absolute
path. In Typora: Preferences → Image → "Copy image to custom folder" →
`~/Pictures/typora-inbox`, with "Apply above rules to local images" and "Auto
escape image URL" on, "Apply above rules to online images" and "Use relative
path if possible" off.

While `E` has a post open in Typora, its front matter carries two Typora keys,
removed on return (`g` strips any left behind): `typora-root-url`, so links
such as `/images/a.jpg` preview from the site's static folder, and
`typora-copy-images-to`, so pasted images go straight to the post's image
folder. Opened outside Hugin, Typora shows site images as broken and puts
pasted ones in the inbox.

Typora sometimes inserts a dragged image (seen with AVIF) as a plain link to
where it came from, such as `~/Downloads`. On return, and before `g`, Hugin
copies such a file into the post's image folder (the original stays) and turns
the link into an image. It also removes the space Typora puts before an image
alone on its line.

Typora has also copied dragged images under the post's folder, joined to the
whole intended path (`content/posts/Users/me/blog/static/...`), linked as
`/../content/posts/Users/...`. Hugin moves such files to where Typora meant to
put them, removes the stray folders and fixes the links.

### Featured image in Typora

Typora shows no front matter image, so while `E` has a post open in Typora the
featured image is the first line of the body, `![Featured image](...)` (or the
line "Featured image: drop one on this line" when the post has none). Drop a
new image on that line, or replace it; on return the last image on the line
becomes the featured image and the line leaves the body. Deleting the line
changes nothing. A `hugin-featured-image` front matter key marks the line, so
`g` finishes the job if Hugin missed Typora's return.

The front matter field is the one the blog's posts use for an image path
(`thumbnail`, `image`…). To name it yourself, set `featured = "cover"` under
`[images]` in `hugin/config.toml`.

After `E` and before `g`, Hugin moves inbox images into the blog and rewrites
the links, whatever form the editor wrote them in (absolute, `file://`, or
relative to the static folder), and turns file paths to site images into site
links. Images are never converted or resized. A post's new images go to
the folder its other images use; otherwise to the blog's date folder (from the
post's date) when it uses them.

Where the blog keeps images is learned from the 10 newest posts that link
images on the site: the folder most of them use, and whether they use date
folders. The first time, Hugin shows what it found to confirm or correct, and
saves it in `hugin/config.toml`:

```toml
[images]
dir = "static/images"     # folder, relative to the site root
url = "/images"           # how posts link it
date_folders = "YYYY/MM"  # "", "YYYY", "YYYY/MM" or "YYYY/MM/DD"
```
