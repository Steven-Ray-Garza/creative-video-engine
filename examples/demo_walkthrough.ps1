<#
.SYNOPSIS
    Interactive 60-second demo walkthrough for creative-video-engine.
.DESCRIPTION
    Demonstrates:
      1. TikTok Shop compliance failure (exit code 4) before rendering
      2. Single canonical brief compiled across veo-3.1 and kling-3.0
      3. Dry-run Kie.ai, Higgsfield, and Manual Handoff exports (zero network)
      4. Full validation suite (scripts/validate.py)
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\examples\demo_walkthrough.ps1
#>
$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
Push-Location -LiteralPath $RepoRoot
try {
    Write-Host "==========================================================" -ForegroundColor Cyan
    Write-Host "  creative-video-engine :: 60-Second Live Walkthrough" -ForegroundColor Cyan
    Write-Host "==========================================================" -ForegroundColor Cyan

    Write-Host ""
    Write-Host "[STEP 1] Pre-render TikTok Shop compliance gate (expect exit code 4)" -ForegroundColor Yellow
    $DemoBadBrief = Join-Path $RepoRoot "out\demo_bad_brief.json"
    New-Item -ItemType Directory -Path (Join-Path $RepoRoot "out") -Force | Out-Null

    python -c "import json; from pathlib import Path; from tools import compiler as c; from tools.common import load_json_file, dumps_rfc8259; b=load_json_file(Path('examples/sample_brand.json')); t=load_json_file(Path('templates/06_problem_solution_narrative.json')); v=load_json_file(Path('examples/sample_vars_06_narrative.json')); r=c.resolve_brief(b,t,v); r['shots'][0]['claims']=[{'text':'Clears skin overnight','is_before_after':True,'evidence_ref':None}]; Path('out/demo_bad_brief.json').write_text(dumps_rfc8259(r), encoding='utf-8')"
    if ($LASTEXITCODE -ne 0) { throw "Failed to build temporary demo brief." }

    $ErrorActionPreference = "Continue"
    python tools/compiler.py audit --brief out/demo_bad_brief.json --profile tiktok_shop
    $AuditExit = $LASTEXITCODE
    $ErrorActionPreference = "Stop"
    if ($AuditExit -ne 4) { throw "Expected compliance exit code 4, got $AuditExit" }
    Write-Host "[OK] Blocked risky AI before/after claim with exit code $AuditExit before spending credits." -ForegroundColor Green

    Write-Host ""
    Write-Host "[STEP 2] Compile ONE compliant brief for veo-3.1 AND kling-3.0" -ForegroundColor Yellow
    python tools/compiler.py compile --brand examples/sample_brand.json --template templates/06_problem_solution_narrative.json --vars examples/sample_vars_06_narrative.json --provider veo-3.1 --profile tiktok_shop --out out/demo_veo31.json
    if ($LASTEXITCODE -ne 0) { throw "veo-3.1 compile failed." }

    python tools/compiler.py compile --brand examples/sample_brand.json --template templates/06_problem_solution_narrative.json --vars examples/sample_vars_06_narrative.json --provider kling-3.0 --profile tiktok_shop --out out/demo_kling30.json
    if ($LASTEXITCODE -ne 0) { throw "kling-3.0 compile failed." }

    python -c "import json; from pathlib import Path; p1=json.loads(Path('out/demo_veo31.json').read_text(encoding='utf-8')); p2=json.loads(Path('out/demo_kling30.json').read_text(encoding='utf-8')); print('  veo-3.1  -> clips:', p1['clip_count'], '| AI durations:', [c['duration_s'] for c in p1['clips'] if c['source_type']=='ai_generated'], '| negative_prompt param:', 'negative_prompt' in p1['clips'][0]['api_parameters']); print('  kling-3.0-> clips:', p2['clip_count'], '| AI durations:', [c['duration_s'] for c in p2['clips'] if c['source_type']=='ai_generated'], '| negative_prompt param:', 'negative_prompt' in p2['clips'][0]['api_parameters'])"
    if ($LASTEXITCODE -ne 0) { throw "Summary print failed." }

    Write-Host ""
    Write-Host "[STEP 3] Dry-run adapter dispatch (zero outbound network calls)" -ForegroundColor Yellow
    python adapters/kie_adapter.py --plan out/demo_veo31.json --dry-run | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "kie_adapter dry-run failed." }
    Write-Host "  [OK] adapters/kie_adapter.py --dry-run prepared unified createTask payloads (20 req/10s guard)." -ForegroundColor Green

    python adapters/higgsfield_adapter.py --action submit --plan out/demo_kling30.json --dry-run | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "higgsfield_adapter dry-run failed." }
    Write-Host "  [OK] adapters/higgsfield_adapter.py --dry-run prepared async submit/status/cancel/delete payloads." -ForegroundColor Green

    python adapters/manual_handoff.py --plan out/demo_veo31.json --target gemini-omni --out out/demo_manual_handoff.json
    if ($LASTEXITCODE -ne 0) { throw "manual_handoff failed." }
    Write-Host "  [OK] adapters/manual_handoff.py exported copy-paste cards to out/demo_manual_handoff.json." -ForegroundColor Green

    if (Test-Path -LiteralPath $DemoBadBrief) {
        Remove-Item -LiteralPath $DemoBadBrief -Force
    }

    Write-Host ""
    Write-Host "[STEP 4] Running full 9-gate verification suite" -ForegroundColor Yellow
    python scripts/validate.py
    if ($LASTEXITCODE -ne 0) { throw "scripts/validate.py failed." }
}
finally {
    Pop-Location
}
