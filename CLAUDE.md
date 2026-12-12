# Karghahyar — Claude Code instructions

@AGENTS.md

## Claude Code specifics

- Work in **plan mode first** (Shift+Tab, or `/plan`) for each step: explore and propose a plan, wait for my approval, then implement.
- Do exactly **one step** of the current phase file per request, then stop and summarize (what was built, how to run tests, what is left).
- Ask before destructive commands (deleting files or databases, `git reset --hard`, force push, mass rename) and before installing system-level software.
- Commit after each finished step with a clear English message. If a step goes wrong, I may use `/rewind`; do not fight it.
- The development machine may be **Windows without Docker**. Check how commands are run in `README.md` and `docs/windows_no_docker.md` (created in step 1.1) before assuming Docker or `make`.
- Phase prompts are in `phases/`. The Persian specs in `docs/` are the source of truth; reply to me in English and write Persian documents to `docs_fa/`.
