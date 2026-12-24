# G-DASH | Research implementation

This repository contains nine anonymized engineering scenes, a score audit and a
compact example of global scheduling and local CAD repair. S01 is development.
Reported test statistics use S02–S09. Project-specific tools, deployment settings
and prompts are outside this distribution.

## Quick start

Use Python 3.11+ in a clean virtual environment.

    python -m pip install -r requirements.txt
    python audit.py
    python harness.py S02
    python harness.py S04 --input gdash_gpt_17.json
    python harness.py S08 --input engineer.json
    python harness.py S03 --build astar

By default the harness builds a new A* draft from scene.json only.
To inspect the archived starting network use python harness.py S02 --input draft.json.
The initial graph and output are saved as initial.json and network.json.
The shared visibility graph supports astar, dijkstra, steiner_kou and ca_astar
(a simple angular cost). These are teaching examples. Check the printed
violations before using a layout. The latest preview and computed topology
are written under runs/<scene>/. Preview-only inputs produce only an image.

## Data and audit

All geometry uses metres in scene-local coordinates. The source is at (0,0).
Each scene contains obstacles, bounds, targets and fixed attachments.
draft.json is the reference initial network. engineer.json is an adapted
engineering reference for display only. A .lines.json file holds display
polylines recovered from a vector figure, without node connectivity.

results.csv contains 324 experiment records for 16 configurations. Blank seeds
denote one result per scene. Blank Q means undefined or unavailable.
The final flag describes retained output. The file column identifies the 223
available full graphs. For 40 additional retained outputs, the preview name
is method[_seed].lines.json. A missing final does not imply a blank model response.
The audit summarizes recorded values and independently checks the aggregate
hard pass flag and Q (absolute tolerance 0.00001) for every listed full graph.
It does not score previews. The hard checks and four-component score live in
checks.py and quality.py. Do not substitute demo runs for archived results.

## Harness

The supplied draft.json files are unchanged. Without --model the harness
only checks and renders the input. With --model and a positive --limit, only
network edges explicitly identified in hard-check violations are eligible.
Each edge receives at most one model proposal, with both endpoints fixed.
The example does not enumerate geometric alternatives or optimize valid layouts.
It returns the first edit that passes all eight checks with a defined Q and,
if requested, visual approval. Otherwise it retains the original graph.
Independent defects may require more than one simultaneous edit and remain unresolved.
The archived S02 draft passes all checks. The newly built S02 draft does not.
For a repair example use S02. The figures in results.csv are archived results.

## Optional model integration

Offline by default. Set MODEL_URL to a trusted HTTPS Chat Completions endpoint,
MODEL_ID to an available model identifier and MODEL_TOKEN in the process
environment. Use a compatible GPT or DeepSeek service, or a compatible gateway
for a Codex model. This adapter does not invoke the Codex CLI.
Never commit credentials. External calls may incur charges.

    python harness.py S02 --limit 5 --model
    python harness.py S02 --limit 5 --model --visual

The proposer receives local pipe and building geometry and returns JSON bends.
The optional critic receives two rendered crops and requires image support
on the same endpoint. Use only data cleared for the configured provider.
Model outputs are data, never executed as code.


## Codex SDK adapter

Install Node.js 22+ and run npm ci. Sign in with your own Codex CLI
using codex login. Run the following from the repository in PowerShell:

    $env:GDASH_BACKEND = "codex-sdk"
    python harness.py S02 --model --limit 5
    python harness.py S02 --model --visual --limit 5
    Remove-Item Env:GDASH_BACKEND

For other shells set GDASH_BACKEND=codex-sdk for the command.
You can set GDASH_CODEX_MODEL to a model available to your account.
The default follows the local Codex configuration. GDASH_CODEX_BIN can
select a trusted Codex executable. The bridge passes JSON over stdin/stdout,
opens no HTTP port and does not require MODEL_TOKEN. Each call starts a
fresh read-only thread in a temporary folder. The SDK handles authentication
and may retain session history. Use an isolated profile without external
tools and only data approved for transfer to the configured provider.
Account usage limits and charges apply.
