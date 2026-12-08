# General finance equations and tracking-error regression

The reported request was `what is trackign error formual` with Grad selected.
The previous runtime retrieved company research and declined to give a formula
because those excerpts did not define tracking error. The UI already supports
KaTeX display and inline equations; the model was not required to emit supported
math delimiters or distinguish general education from document evidence.

The existing SSE runtime now recognizes a narrow, full-match set of general
tracking-error definition/formula requests, including the reported typo. It
answers from a reviewed educational reference before requesting unrelated fund
research, embeddings or model calls. The answer is explicitly general finance
knowledge, not a measured Grad metric or a claim about any fund manual. It cites
[MSCI IndexMetrics, Appendix A, page 27](https://www.msci.com/documents/1296102/1336482/Introducing_MSCI_IndexMetrics.pdf/23cbc36f-cf2c-4bf0-96c3-206eecdfdf6d#page=27),
which defines tracking error as annualized standard deviation of active returns.

The response gives active returns, their mean, the conventional **sample** standard
deviation with n-1, and separate square-root-of-time annualization. It defines n,
return alignment/units/frequency, and m (12 monthly or conventionally 252 daily
trading observations). It does not calculate any actual fund metric. Sample and
annualization conventions are stated rather than silently assumed.

Full matching deliberately excludes actual fund values/calculations, company
questions, manual/document requests, fund policies, supplied numeric observations,
and compound requests. Those continue through existing fund/evidence boundaries.
Selected fund context alone does not turn a general finance question into a
fund-specific measurement request. No retrieved source cards or citation numbers
are fabricated; the authoritative external reference is an ordinary answer link.
The trace marks `answer.basis=general_finance` without logging new private content.

Model instructions additionally distinguish general educational definitions from
fund/document claims, forbid attributing general knowledge to unrelated excerpts,
and require `\[...\]` display / `\(...\)` inline LaTeX outside backticks and code
fences. These delimiters already render in the compact and expanded chatbot;
frontend runtime code need not change. Other model-generated finance answers
remain subject to model correctness; this is not a general-purpose calculator or
proof that every finance question is now answered correctly.

Validation: 620 API tests passed, 16 environment-dependent database/private-fixture
checks skipped; Ruff lint, format and whitespace checks passed. Tests exercise
the exact request, typo variants, local/SQL modes, four fund selections, absence
of embedding/model/retrieval calls for the reviewed answer, unchanged document/
measured-value boundaries, no inherited company attribution, and general/math
prompt rules. No model, database write, deployment or private document change.

Companion UI tests use the exact public API answer as a fixture and verify three
KaTeX display equations, correct sample/annualization expressions, no KaTeX parse
errors, no code-fenced math, and the reference link in both compact and expanded
views. They add regression coverage only; they do not change rendering behavior.

After review, protect the existing feedback SQLite store before an API deployment.
Then verify the original typo question with Grad selected on the authenticated
development site: the formula should render at the beginning, with a general
finance label and an MSCI link. A manual-specific question must still use relevant
manual evidence; a question asking Grad's actual tracking error must not substitute
the educational formula for a measured value. No deployment was performed here.
