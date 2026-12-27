# Run from the repo root:  powershell -ExecutionPolicy Bypass -File k8s\setup-secrets.ps1
$ErrorActionPreference = "Stop"
function Step($msg) { Write-Host "`n=== $msg ===" -ForegroundColor Cyan }

Step "1. AWS Secrets Manager: add RESUME_* keys"
uv run --project backend python k8s\add_aws_secret_keys.py
if ($LASTEXITCODE -ne 0) { throw "AWS secret step failed" }

Step "2. Namespace + ConfigMap"
kubectl apply -f k8s\namespace.yaml
kubectl apply -f k8s\configmap.yaml

Step "3. Bootstrap secret aws-creds (kind only; EKS uses IRSA)"
$ak = aws configure get aws_access_key_id
$sk = aws configure get aws_secret_access_key
if (-not $ak -or -not $sk) { throw "AWS keys not found in ~/.aws" }
# dry-run | apply makes the step idempotent
kubectl create secret generic aws-creds -n resume-agent `
  --from-literal=AWS_ACCESS_KEY_ID=$ak --from-literal=AWS_SECRET_ACCESS_KEY=$sk `
  --dry-run=client -o yaml | kubectl apply -f -
Remove-Variable ak, sk

Step "4. External Secrets Operator (Helm)"
if (-not (Get-Command helm -ErrorAction SilentlyContinue)) {
  throw "helm not found. Install it (winget install Helm.Helm) and open a new terminal"
}
helm repo add external-secrets https://charts.external-secrets.io 2>$null
helm repo update external-secrets
helm upgrade --install external-secrets external-secrets/external-secrets `
  -n external-secrets --create-namespace --set installCRDs=true --wait --timeout 5m

Step "5. SecretStore + ExternalSecret"
kubectl apply -f k8s\secretstore.yaml
kubectl apply -f k8s\externalsecret.yaml

Step "6. Wait for sync"
kubectl wait --for=condition=Ready externalsecret/app-secrets -n resume-agent --timeout=90s
kubectl get secretstore,externalsecret -n resume-agent
kubectl get secret -n resume-agent
Write-Host "`nDone. app-secrets synced from AWS." -ForegroundColor Green
