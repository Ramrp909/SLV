# Phase 4: Purchasing and Company Dues — Task Status

Source of truth: `docs/ai-build-task-planner.md` (Phase 4, T-401 to T-405).
Gate 4: enter a purchase, pay the company, return goods, check dues and stock value.

| Task | Title | Depends on | Status | Report | Findings | Approved |
|------|-------|------------|--------|--------|----------|----------|
| T-401 | Purchase GST calculation (pure) | T-302, T-102 | approved | docs/workflow/reports/T-401-report.md | — | — |
| T-402 | Purchases create API | T-401, T-103, T-105, T-201 | approved | docs/workflow/reports/T-402-report.md | — | — |
| T-403 | Company payments and dues | T-402 | approved | docs/workflow/reports/T-403-report.md | — | — |
| T-404 | Purchase returns (provisional) | T-402 | approved | docs/workflow/reports/T-404-report.md | — | — |
| T-405 | Company ledger API | T-403, T-404 | approved | docs/workflow/reports/T-405-report.md | — | — |

Status values: `pending` \| `in-progress` \| `review` \| `changes-requested` \| `approved` \| `blocked`.
Rule: a new Agent Manager session starts only when the prior task is `approved`.
