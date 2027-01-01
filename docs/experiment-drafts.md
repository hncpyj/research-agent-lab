# Custom experiments

Open a session, then choose **Code → Custom experiment → Design and write code**.
This works with a research brief alone. If hypotheses are available, the button
uses the highest feasibility score. To guide the design, put the treatment,
baseline, outcome definition, units, data schema and constraints in the brief.
The model can design a simulation, empirical comparison or analytical study with
two or more conditions and one numeric outcome. A qualitative question may
need a different research method.

In the legacy pipeline, Phase 5 also takes this path automatically if no
scaffold or matching benchmark is available. Resume reuses an unchanged
draft. The button requests a new version and may spend API credits. A failed
attempt leaves the previous version intact. A changed brief or hypothesis
requires a fresh draft before download. A declared dataset still goes through
the normal study audit and approval flow when running the full pipeline.

## Models and discovery

The session's existing model settings, credentials and budgets apply. On a
local installation the configured Ollama model can supply both the design
and the Python code. Hosted installations require an available API route.

By default, model-generated method keywords and optionally a Python library
name are sent to GitHub's public repository search. A prompt requests generic
terms, but sensitive studies should set `GITHUB_TOOL_SEARCH=0` before starting
the server. This setting disables GitHub requests, independently of the model
provider. Discovery uses no GitHub credentials. A search failure is recorded
and the model can still write an independent implementation.

The service examines repository metadata and extracts import examples or
checks for a Python package entry point. Matching imports indicate module
name overlap only. They do not establish provenance, license compatibility
or correctness of an API call. Repository code is never installed or run.

## Reviewing a draft

The ZIP includes the design, search record, generated Python, a command-line
runner, repeatability tests, dependencies and a README. Review the formula,
effect direction, data assumptions, code and dependency sources. Resolve
commented imports manually. Use an isolated environment with no credentials
and only the inputs you intend to share. Follow the included README to test
and run the reviewed code. Empirical studies require a real input file.

Static checks can detect some malformed or incomplete responses. They cannot
prove a program safe or scientifically valid. Drafts are stored separately
from approved experiments. Saving a draft stops the pipeline before execution
and creates no results, approval or publication claims.
