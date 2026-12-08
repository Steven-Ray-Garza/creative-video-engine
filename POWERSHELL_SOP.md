# Windows PowerShell 5.1 Standard Operating Procedure

1. Always invoke `python` (never `python3`).
2. Run one command per line (never use `&&` in Windows PowerShell 5.1).
3. All files are UTF-8 without BOM with LF (`\n`) line endings.

## Local Install & Verification

```powershell
powershell -ExecutionPolicy Bypass -File .\init_creative_video_engine.ps1
Set-Location .\creative-video-engine
python scripts/validate.py
```

## Example Compilation Commands

```powershell
python tools/compiler.py compile --brand examples/sample_brand.json --template templates/06_problem_solution_narrative.json --vars examples/sample_vars_06_narrative.json --provider veo-3.1 --profile tiktok_shop --out out/veo31_plan.json
python adapters/kie_adapter.py --plan out/veo31_plan.json --dry-run
python adapters/manual_handoff.py --plan out/veo31_plan.json --target gemini-omni
```
