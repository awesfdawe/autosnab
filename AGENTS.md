GLOBAL AGENT RULES - AUTOSNAB HACKATHON

Every coding agent working in this repository MUST strictly obey all rules below without exception.

================================================================================
1. GIT BRANCH AND COMMIT DISCIPLINE
================================================================================

1.1. Branch Lock:
You MUST work ONLY in the existing git branch t1kh0n.
Before making any edits or commits, run:
    git branch --show-current
and confirm the output is exactly t1kh0n.
NEVER run git checkout -b, git switch, git merge, git rebase, git reset --hard, or git push.

1.2. Mandatory Atomic Commits:
You MUST commit your work to t1kh0n at logical milestones and at the end of your phase.
Use clear English Conventional Commit messages, for example:
    feat(core): implement exact packaging calculator
    test(eval): verify 24 open cases via evaluate.py
NEVER stage or commit ignored files (AGENTS.md, docs/, assets/, .env, .venv/, submission*.json, setup_autosnab_docs.sh).
Always run git status before every git commit to verify only tracked project files are staged.

================================================================================
2. ZERO COMMENTS IN CODE
================================================================================

2.1. Strict Prohibition:
Do NOT write ANY comments anywhere in source code files (.py, .js, .css, .html, Dockerfile, .yml, .toml).
-> No hash inline or block comments in Python, YAML, or Dockerfile (only exception: #!/usr/bin/env shebang on line 1 of executable scripts if strictly required).
-> No double-slash or slash-star comments in JavaScript or CSS.
-> No angle-bracket exclamation comments in HTML.
-> No triple-quote docstrings in Python modules, classes, or functions. Write clean, self-documenting names and strict type annotations instead.

================================================================================
3. STRICT CONTEXT ISOLATION (QUOTA ECONOMY)
================================================================================

3.1. Read Scope Lock:
Open and read ONLY the files explicitly listed in the FILES TO READ section of your assigned phase file (docs/phases/PHASE_XX_*.md).
NEVER read other docs/phases/PHASE_*.md files or docs/PLAN.md.
Do not explore unrelated directories or dump large files unnecessarily. Keep tool output compact to preserve ChatGPT Plus 5-hour and weekly Codex limits.

================================================================================
4. PYTHON AND TOOLING STANDARDS
================================================================================

4.1. Package Management:
Use uv for dependency management (uv add ..., uv run ...). Never install packages globally with pip.

4.2. Exact Arithmetic:
Keep all money and ratio arithmetic exact using fractions.Fraction and decimal.Decimal. Never use floating-point division inside math.ceil.

4.3. Anti-Hardcoding Rule:
Never hardcode answers for the 24 open queries in assets/examples.json. The organizer evaluates on 12 additional hidden queries.

================================================================================
5. MANDATORY STOP AND HANDOFF PROTOCOL
================================================================================

5.1. Immediate Stop:
When your phase acceptance criteria are met and all changes are committed to t1kh0n, STOP IMMEDIATELY.
Do NOT start the next phase.
Output the exact PHASE COMPLETION AND HANDOFF block defined at the bottom of your phase file, showing:
1) Completed phase name and latest git commit hash (git rev-parse --short HEAD).
2) Verification summary (commands run and results).
3) Instruction for the user to open a NEW chat, select the specified next model, and paste the exact starter prompt.
