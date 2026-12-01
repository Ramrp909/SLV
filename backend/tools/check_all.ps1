# backend\tools\check_all.ps1   (run from backend\ with (venv) active)
$env:GIT_PAGER = "cat"
function H($t) { Write-Host "`n=== $t ===" -ForegroundColor Cyan }
H "env"
git branch --show-current
python -c "import sys; print(sys.executable)"
pip list 2>$null | Select-String "^psycopg"
H "pytest whole suite"
python -m pytest -q -rs 2>&1 | Select-Object -Last 4
H "concurrency x3"
1..3 | ForEach-Object { python -m pytest -m concurrency -q 2>&1 | Select-Object -Last 1 }
H "marker counts"
foreach ($m in "unit","db","api","concurrency","acceptance") { "$m : " + (python -m pytest --collect-only -q -m $m 2>&1 | Select-Object -Last 1) }
H "ruff"
python -m ruff check . | Select-Object -Last 3 ; "ruff check exit: $LASTEXITCODE"
python -m ruff format --check . | Select-Object -Last 3 ; "ruff format exit: $LASTEXITCODE"
H "migrations and schema"
python manage.py makemigrations --check --dry-run ; "makemigrations exit: $LASTEXITCODE"
python manage.py spectacular --validate --fail-on-warn --file NUL 2>&1 | Select-Object -Last 3 ; "spectacular exit: $LASTEXITCODE"
python manage.py export_openapi | Out-Null
H "git"
git --no-pager diff --stat -- ../docs/openapi.json
git --no-pager status --short
git --no-pager diff HEAD --numstat
H "removed lines in existing non-test files"
git --no-pager diff HEAD -- . ":(exclude)*test*" ../AGENTS.md ../docs/decisions.md | Select-String "^-" | Select-String -NotMatch "^---"
H "deleted tests (must be empty)"
git --no-pager diff HEAD | Select-String "^-\s*(def test_|class Test)"
H "float / now / today in the stock app (only the updated_at line may appear)"
Select-String -Path apps\stock\*.py -Exclude "test_*.py" -Pattern "float\(|\.now\(|today\("
H "done"