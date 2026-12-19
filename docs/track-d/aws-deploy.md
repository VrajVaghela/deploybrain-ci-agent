# Track D · AWS EC2 Deployment Runbook

## 1. AWS Resources (Console or CLI)

- **Region:** `us-east-1`
- **S3 Bucket:** private, SSE-S3 encrypted bucket `deploybrain-logs`
- **CloudWatch Log Group:** `/deploybrain/app` with **1-day retention**
- **IAM Instance Role (`deploybrain-ec2-role`):** attach an inline policy scoped to:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["s3:ListBucket"],
      "Resource": "arn:aws:s3:::deploybrain-logs"
    },
    {
      "Effect": "Allow",
      "Action": ["s3:PutObject", "s3:GetObject"],
      "Resource": "arn:aws:s3:::deploybrain-logs/logs/*"
    },
    {
      "Effect": "Allow",
      "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"],
      "Resource": "arn:aws:logs:us-east-1:*:log-group:/deploybrain/app:*"
    },
    {
      "Effect": "Allow",
      "Action": ["cloudwatch:PutMetricData", "cloudwatch:ListMetrics"],
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": ["bedrock:InvokeModel"],
      "Resource": "arn:aws:bedrock:us-east-1::foundation-model/<BEDROCK_MODEL_ID>"
    }
  ]
}
```

> Replace `<BEDROCK_MODEL_ID>` with the chosen model ID if live Bedrock investigation is enabled; omit or leave unused while running offline.

## 2. EC2 Instance & Security Group

- **Instance:** Ubuntu 24.04 LTS `t3.small` with `deploybrain-ec2-role` attached
- **Inbound Security Group:**
  - `TCP 8000` from `0.0.0.0/0` (or GitHub webhook IP ranges / reverse proxy)
  - `TCP 22` from team IPs only
  - Keep `TCP 8501` **closed** (reach dashboard via SSH tunnel)

## 3. Host Setup

```bash
sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2 git
sudo usermod -aG docker $USER
# Re-login, then clone and configure .env (omit S3_ENDPOINT_URL!)
git clone https://github.com/VrajVaghela/deploybrain-ci-agent.git
cd deploybrain-ci-agent
```

Create `.env` on the EC2 host (never commit):

```env
POSTGRES_USER=deploybrain
POSTGRES_PASSWORD=<strong-password>
POSTGRES_DB=deploybrain
DATABASE_URL=postgresql+psycopg://deploybrain:<strong-password>@postgres:5432/deploybrain
GITHUB_WEBHOOK_SECRET=<webhook-secret>
GITHUB_TOKEN=<github-pat>
DASHBOARD_API_TOKEN=<api-bearer-token>
S3_BUCKET=deploybrain-logs
AWS_REGION=us-east-1
CLOUDWATCH_ENABLED=1
```

## 4. Start & Verify (Gate G7)

On **EC2** (with `docker-compose.aws.yml` enabling the `awslogs` driver):

```bash
docker compose -f docker-compose.yml -f docker-compose.aws.yml up -d --build
docker compose exec app python -m deploybrain.observability.store --init
docker compose exec app python -m deploybrain.observability.preflight
```

On a **local laptop** (without AWS credentials, starting LocalStack too):

```bash
docker compose --profile local up -d
```

All `preflight` checks must print `PASS` (with STS account masked to last 4 digits).

Open the dashboard locally via SSH tunnel:

```powershell
ssh -L 8501:localhost:8501 ubuntu@<EC2_PUBLIC_IP>
```

Then browse `http://localhost:8501`, run a replay from `5_Replay.py`, and confirm metrics in CloudWatch (`DeployBrain` namespace) and logs in `/deploybrain/app`.
