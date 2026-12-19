# C7 · Run a live Amazon Bedrock pilot from Windows

Start in the DeployBrain repository with PowerShell. **Steps 1–5 send no model requests.** Step 6 authorizes a short paid tool exchange. Step 7 separately authorizes one paid investigation. You can stop after any step.

C7 connects to Amazon Nova Lite in Northern Virginia (`us-east-1`). The classifier, fixture reads, policy checks and SQLite spending ledger run locally. The model receives a synthetic test and, when requested, the pilot's synthetic source and diff. You do not need EC2, Docker, S3, a GitHub token, a public endpoint or a Bedrock API key. The webhook service and replay dashboard do not start C7. Publishing stays disabled.

## 1. Verify the checkout offline

Open PowerShell at the repository root. On the development PC use `Set-Location -LiteralPath 'E:\vraj\Projects\amazonwinterhacks'`. Use a trusted checkout because the classifier is a serialized Python artifact.

**Existing setup** — if `.venv\Scripts\python.exe` already exists with the C7 dependencies, go to the preflight block. **Fresh setup** — with [uv](https://docs.astral.sh/uv/getting-started/installation/) installed, run this once. Dependency installation can download packages. The CRT extra enables the browser-based AWS CLI login method in step 4.

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r pyproject.toml --extra observability --extra dev --extra dashboard "boto3[crt]>=1.42.0,<2"
uv pip check --python .venv\Scripts\python.exe
```

Run this **preflight** in every new PowerShell session.

```powershell
$python = Join-Path $PWD '.venv\Scripts\python.exe'
$env:PYTHONPATH = Join-Path $PWD 'src'
& $python -m deploybrain.bedrock preflight
```

Expect `state=preflight_ok`, `mode=offline`, `requests=0`, `target=amazon.nova-lite-v1:0`, `region=us-east-1` and `route=test_failure` in the JSON. This checks local artifacts and SDK request shapes. It cannot prove account permissions, quota or model behavior. Stop if it fails.

## 2. Confirm the account, model and spending limit

1. Use the team's approved AWS account. If starting from scratch, [create the account](https://docs.aws.amazon.com/accounts/latest/reference/manage-acct-creating.html), complete verification and billing setup, then [protect root access with MFA](https://docs.aws.amazon.com/IAM/latest/UserGuide/root-user-best-practices.html). Use a separate identity for the pilot. Never give the app root credentials.
2. Have the account owner select **US East (N. Virginia)**, open **Amazon Bedrock → Model catalog** and check **Amazon Nova Lite**, version 1. Verify the account can use on-demand, in-region inference. Skip the playground. This pilot uses the [in-region model ID](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-nova-lite.html), without a `us.` prefix. Amazon models [do not need a Marketplace subscription](https://docs.aws.amazon.com/bedrock/latest/userguide/model-access-product-ids.html). Account restrictions and quotas can still prevent access.
3. Ask the owner to confirm the region and synthetic prompt are approved and check [model invocation logging](https://docs.aws.amazon.com/bedrock/latest/userguide/model-invocation-logging.html). Enabled account logging may retain inputs and responses. Never substitute private build logs, tokens or repository contents.
4. Agree on a maximum spend. In **Billing and Cost Management → Budgets → Create budget**, set an account cost budget with email alerts. [AWS Budgets can lag](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-managing-costs.html). C7 separately reserves spend locally before starting each live command.

| Command | Maximum model requests | Local reservation | USD equivalent |
|---|---:|---:|---:|
| `qualify` | 2 | 1,501,440 nanos | $0.00150144 |
| `investigate` | 3 | 2,897,280 nanos | $0.00289728 |
| One of each | 5 | 4,398,720 nanos | $0.00439872 |

One USD equals 1,000,000,000 nanos. C7 uses the [AWS regional price list](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonBedrock/current/us-east-1/index.json) checked on 19 December 2026. Standard uncached Nova Lite input costs $0.06 per million tokens and output costs $0.24 per million. The application reserves 12,000 input tokens per request and caps output at 128 tokens for qualification or 1,024 for investigation. Actual charges depend on usage and AWS pricing. Check [current pricing](https://aws.amazon.com/bedrock/pricing/) before running. If prices differ, stop and update the [C7 rate table](../../src/deploybrain/bedrock/nova.py) and tests first. Track D's `BEDROCK_*_NANOS` variables do not change this pilot.

## 3. Give one operator permission to invoke Nova Lite

The AWS administrator does this once. Copy the [policy template](bedrock-invoke-policy.json). In the copy you paste into AWS, replace **111122223333** with the 12-digit **target account ID** without spaces or hyphens. Keep the double colon before `foundation-model`. Only the default project ARN contains the account ID. Leave the repository template unchanged.

The policy allows only `bedrock:InvokeModel` on the selected model and the account's regional default project, following the [Converse API permissions](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_Converse.html). No streaming, model listing, Marketplace administration, S3, CloudWatch or GitHub permission is required. Attach the policy to a dedicated identity with no broader model access. It cannot remove permissions granted elsewhere.

**A. Team uses IAM Identity Center** — recommended when the team has an organization instance.

1. In **IAM Identity Center → Users**, select the operator or [add the user](https://docs.aws.amazon.com/singlesignon/latest/userguide/addusers.html) through the team's identity provider.
2. In **Multi-account permissions → Permission sets → Create permission set**, choose **Custom permission set**, paste the edited JSON under **Inline policy** and name it `DeployBrainC7`. Choose a short session duration, for example one hour.
3. In **AWS accounts**, select the target account → **Assign users or groups** → choose the operator → select `DeployBrainC7` → **Submit**. Wait for provisioning. Share the access portal start URL and IAM Identity Center region privately. That region may differ from the model region. See [permission sets](https://docs.aws.amazon.com/singlesignon/latest/userguide/howtocreatepermissionset.html) and [account assignments](https://docs.aws.amazon.com/singlesignon/latest/userguide/assignusers.html).

**B. Standalone account without team SSO** — use an approved, dedicated IAM console identity with a temporary CLI session.

1. In **IAM → Policies → Create policy → JSON**, paste the edited policy, review and save it as `DeployBrainC7Invoke`.
2. Use a dedicated non-root sign-in. If needed, the administrator can [create a console user](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_users_create.html) under **IAM → Users → Create user** and [register MFA](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_mfa_enable_virtual.html). Do not create programmatic access keys.
3. Under that identity's **Permissions**, attach `DeployBrainC7Invoke` and AWS's [SignInLocalDevelopmentAccess](https://docs.aws.amazon.com/aws-managed-policy/latest/reference/SignInLocalDevelopmentAccess.html) for local browser login. The latter enables sign-in and is separate from model access.

## 4. Install AWS CLI v2 and sign in

1. Download the [official Windows x64 installer](https://awscli.amazonaws.com/AWSCLIV2.msi) using the [AWS installation instructions](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html). Complete the installation. Reopen PowerShell at the repository root and rerun the preflight block from step 1.
2. Run `aws --version`. Use a current AWS CLI v2. The standalone browser flow requires version 2.32.0 or later.
3. Choose **one** path matching step 3. Use a fresh profile name, here `deploybrain-c7`. Do not paste credentials into the repository, a chat, a screenshot or the shell.

**A. IAM Identity Center** — [configure SSO](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sso.html) once, then use the login command to refresh it.

```powershell
aws configure sso --profile deploybrain-c7
aws sso login --profile deploybrain-c7
```

Use session name `deploybrain`, the team's SSO start URL and SSO region, and registration scope `sso:account:access`. Approve the browser prompt. Select the approved account, role `DeployBrainC7`, client region `us-east-1` and output `json`.

**B. Standalone console identity** — [sign in with your browser](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sign-in.html). Choose the dedicated non-root identity in the browser, with region `us-east-1` if prompted. Boto3 needs the [CRT extra](https://docs.aws.amazon.com/sdkref/latest/guide/feature-login-credentials.html) installed in step 1.

```powershell
aws login --profile deploybrain-c7 --region us-east-1
```

## 5. Verify the identity before spending

Use a clean PowerShell session without credential or endpoint overrides. The check below prints no credentials. It stops if common environment overrides could select a different identity. Resolve any override in a separate clean shell and repeat step 1. Use this same session for the remaining steps.

```powershell
$overrides = Get-ChildItem Env: | Where-Object {
    $_.Name -match '^AWS_(ACCESS_KEY_ID|SECRET_ACCESS_KEY|SESSION_TOKEN|DEFAULT_PROFILE|ROLE_ARN|WEB_IDENTITY_TOKEN_FILE|BEARER_TOKEN_BEDROCK|ENDPOINT_URL.*)$'
}
if ($overrides) { throw 'Use a clean shell without AWS credential or endpoint overrides.' }
$env:AWS_PROFILE = 'deploybrain-c7'
$env:AWS_REGION = 'us-east-1'
$env:AWS_DEFAULT_REGION = 'us-east-1'
$env:AWS_EC2_METADATA_DISABLED = 'true'
aws sts get-caller-identity --profile $env:AWS_PROFILE --region us-east-1 --query '{Account:Account,Role:Arn}' --output json --no-cli-pager
if ($LASTEXITCODE -ne 0) { throw 'AWS sign-in failed. Stop before the paid steps.' }
& $python -c "import boto3; print('Python credential source:', boto3.Session().get_credentials().method)"
if ($LASTEXITCODE -ne 0) { throw 'Python could not load the selected profile.' }
```

[STS GetCallerIdentity](https://docs.aws.amazon.com/cli/latest/reference/sts/get-caller-identity.html) contacts AWS and shows your account and principal. Verify both privately. Expect Python to print `sso` for A or `login` for B. Stop if the identity or credential source is unexpected. STS success alone does not confirm model access. If your team has a quota of zero, resolve it with the account owner before attempting the pilot.

Set limits **only if approved**. These example limits allow up to $0.003 per command and $0.005 per UTC day in this local ledger. A command can spend less than its reservation. These caps do not govern other AWS work, users or computers.

```powershell
$env:DEPLOYBRAIN_BEDROCK_RUN_NANOS = '3000000'
$env:DEPLOYBRAIN_BEDROCK_DAY_NANOS = '5000000'
```

## 6. Paid step · qualify the tool exchange

Run this single command once. Nova must ask for a synthetic code and return it correctly after the tool response.

```powershell
& $python -m deploybrain.bedrock qualify --authorize-live
```

**Continue only if the JSON reports `state=qualified`, `reason=tool_round_trip` and two requests.** A failed or interrupted call may still be billed. Do not repeat calls automatically.

## 7. Paid step · investigate the pilot

Use the same Windows user, AWS profile, account and UTC day. Run once after successful qualification.

```powershell
& $python -m deploybrain.bedrock investigate --authorize-live
```

- **`preview_ready`** — inspect the tool reads, E1–E3 evidence, V1–V9 checks and the safe one-line diff. CI remains unknown. Nothing is applied, run or published.
- **`needs_review`** — keep the reported reason. A refusal can be the correct result. Never describe it as a verified fix.
- **`blocked`** — resolve the local gate first. Review the ledger before retrying after an interruption.
- Keep only approved evidence such as the sanitized state, model, region, token counts, estimated cost and checks. A successful pilot demonstrates a real model operating on synthetic data. It does not establish live GitHub ingestion or a repaired build.

The ledger is `$HOME\.deploybrain\c7-bedrock.sqlite3`. Keep it private and intact. It stores local accounting and reports, including a diff for an approved synthetic preview. A missing cost estimate means the full reservation remains charged locally. Review actual charges with the account owner in AWS Billing.

## 8. Troubleshoot and finish

| Symptom | Action |
|---|---|
| `No module named deploybrain` | Reopen the repository root and rerun step 1. Use the same Python executable for every command. |
| `authorization_required` | This is the expected refusal without the live flag. Only proceed after approval. |
| `invalid_budget` or `budget_exhausted` | Check both positive integer limits, the reservation table, UTC-day spend and time remaining. Do not raise the limit without approval. |
| `qualification_required` | Check the profile, local user and UTC day. Qualification must have succeeded for this configuration. |
| `provider_unavailable`, `deadline` or `worker_unavailable` | Check sign-in expiry, the SDK environment, account and region, model access, quota, policy ARNs and HTTPS connectivity. The CLI intentionally omits raw provider errors. Check spend before retrying. |
| `probe_tool_denied` or `probe_result_mismatch` | The model did not complete the expected exchange. Keep investigation disabled. |
| `utc_day_closing` | Wait until after 00:00 UTC (05:30 IST), then qualify for the new day if authorized. |
| `day_locked`, `overrun` or a ledger error | Stop. Reconcile the pending run and charges with the owner. Preserve the database and never reset it to bypass a limit. |

For standalone browser login, use `aws logout --profile deploybrain-c7`. For SSO, [`aws sso logout`](https://docs.aws.amazon.com/cli/latest/reference/sso/logout.html) clears cached SSO sessions across profiles, so plan for other sessions to be signed out too. Close the shell to discard its environment settings. Have the owner remove the temporary assignment or access policy after the demo. The pilot does not provision an endpoint or server to terminate.
