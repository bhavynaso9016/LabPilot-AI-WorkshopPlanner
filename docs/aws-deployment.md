# Deploying LabPilot on AWS

LabPilot is a single stateless container plus a PostgreSQL database, so it maps cleanly onto
managed AWS services. Two options, from simplest to most flexible:

## Option A: AWS App Runner + Amazon RDS (smallest operational effort)

1. **Database**: create an Amazon RDS for PostgreSQL instance (db.t4g.micro is enough for a lab)
   in a private subnet. Note the endpoint, database name, user and password.
2. **Secrets**: store `JWT_SECRET`, `DATABASE_URL`, `OPENAI_API_KEY` and `GRAPH_CLIENT_SECRET`
   in AWS Secrets Manager. Never bake them into the image.
3. **Image**: push the image to Amazon ECR:
   ```bash
   aws ecr create-repository --repository-name labpilot
   aws ecr get-login-password | docker login --username AWS --password-stdin <account>.dkr.ecr.<region>.amazonaws.com
   docker build -t <account>.dkr.ecr.<region>.amazonaws.com/labpilot:1.0.0 .
   docker push <account>.dkr.ecr.<region>.amazonaws.com/labpilot:1.0.0
   ```
4. **Service**: create an App Runner service from the ECR image, port `8000`, health check path
   `/health`, a VPC connector to reach RDS, and the secrets mapped as environment variables.
5. **CI/CD**: extend `.github/workflows/ci.yml` with a deploy job that uses
   `aws-actions/configure-aws-credentials` (OIDC role, no long-lived keys), pushes to ECR on `main`
   and lets App Runner auto-deploy the new image.

## Option B: Amazon ECS on Fargate behind an Application Load Balancer

Use this when the lab needs private networking, several services (e.g. a separate worker for
agent jobs) or blue/green deployments:

- ECS task definition with the same image, `secrets` pulled from Secrets Manager,
  CPU 0.25 vCPU / 512 MB to start, container health check on `/health`.
- ALB with HTTPS (ACM certificate), target group health check `/health`.
- RDS PostgreSQL in private subnets; security group allows 5432 only from the ECS tasks.
- CloudWatch Logs for container output; alarms on 5xx rate and unhealthy targets.

## Identity in production

The built-in JWT login is meant for the prototype. In a corporate tenant the natural next step is
to validate Microsoft Entra ID tokens (OIDC) instead of local passwords and map Entra groups to
LabPilot roles (`admin`, `organizer`, `member`).
