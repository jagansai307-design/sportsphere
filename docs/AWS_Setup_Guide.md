# SportSphere — AWS Setup & EC2 Deployment Guide

This guide walks through provisioning **IAM least-privilege access**, **Amazon DynamoDB**, **Amazon SNS**, and deploying **SportSphere** on an **Amazon EC2 Ubuntu 22.04 / 24.04 LTS** instance using **Gunicorn**, **systemd**, and **Nginx**.

> **Zero Hardcoded Credentials:** Never store `AWS_ACCESS_KEY_ID` or `AWS_SECRET_ACCESS_KEY` inside source code or `.env` on EC2. Attach an **IAM Instance Role** so Boto3 automatically uses short-lived credentials from the EC2 Instance Metadata Service (IMDSv2).

---

## 1. Prerequisites
- An AWS account with permissions to create IAM policies/roles, DynamoDB tables, SNS topics, and EC2 instances.
- An AWS Region chosen consistently across all resources (e.g., `us-east-1`).
- Replace `ACCOUNT_ID` and `us-east-1` below with your actual 12-digit AWS account ID and region.

---

## 2. IAM Least-Privilege Policy & EC2 Role

### 2.1 Create Customer Managed Policy (`SportSphereAppPolicy`)
In **IAM → Policies → Create policy → JSON**, paste:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "DynamoDBTableAndIndexAccess",
      "Effect": "Allow",
      "Action": [
        "dynamodb:GetItem",
        "dynamodb:PutItem",
        "dynamodb:UpdateItem",
        "dynamodb:DeleteItem",
        "dynamodb:Query",
        "dynamodb:Scan",
        "dynamodb:ConditionCheckItem",
        "dynamodb:DescribeTable"
      ],
      "Resource": [
        "arn:aws:dynamodb:us-east-1:ACCOUNT_ID:table/SportSphere_Users",
        "arn:aws:dynamodb:us-east-1:ACCOUNT_ID:table/SportSphere_Users/index/*",
        "arn:aws:dynamodb:us-east-1:ACCOUNT_ID:table/SportSphere_Events",
        "arn:aws:dynamodb:us-east-1:ACCOUNT_ID:table/SportSphere_Events/index/*",
        "arn:aws:dynamodb:us-east-1:ACCOUNT_ID:table/SportSphere_Bookings",
        "arn:aws:dynamodb:us-east-1:ACCOUNT_ID:table/SportSphere_Bookings/index/*"
      ]
    },
    {
      "Sid": "SNSPublishAndHealthCheck",
      "Effect": "Allow",
      "Action": [
        "sns:Publish",
        "sns:GetTopicAttributes"
      ],
      "Resource": "arn:aws:sns:us-east-1:ACCOUNT_ID:SportSphere-Ticket-Notifications"
    }
  ]
}
```

> **Note for Running `db_init.py`:** Creating tables is a one-time setup step. Either run `python db_init.py` from an admin workstation / CloudShell, **or** temporarily attach `dynamodb:CreateTable` and `dynamodb:ListTables` during initial provisioning, then remove them afterwards to maintain strict runtime least-privilege.

### 2.2 Create IAM Role (`SportSphereEC2Role`)
1. Go to **IAM → Roles → Create role**.
2. Select **AWS service** → **EC2**.
3. Attach **`SportSphereAppPolicy`**.
4. Name the role **`SportSphereEC2Role`** and create it.
5. Attach **`SportSphereEC2Role`** to your EC2 instance (**EC2 → Instances → Actions → Security → Modify IAM role**).

---

## 3. Amazon SNS Configuration

### 3.1 Create Standard Topic
Using AWS CLI (or AWS Console → **Amazon SNS → Topics → Create topic**):

```bash
aws sns create-topic \
  --name SportSphere-Ticket-Notifications \
  --region us-east-1
```

Copy the returned `TopicArn`:
```text
arn:aws:sns:us-east-1:ACCOUNT_ID:SportSphere-Ticket-Notifications
```

### 3.2 Subscribe an Email Endpoint (Testing / Alerts)
```bash
aws sns subscribe \
  --topic-arn arn:aws:sns:us-east-1:ACCOUNT_ID:SportSphere-Ticket-Notifications \
  --protocol email \
  --notification-endpoint your-email@example.com \
  --region us-east-1
```

Open your inbox and click **Confirm subscription** in the AWS email. Until confirmed, notifications stay in `PendingConfirmation` state.

### 3.3 Quick Smoke Test
```bash
aws sns publish \
  --topic-arn arn:aws:sns:us-east-1:ACCOUNT_ID:SportSphere-Ticket-Notifications \
  --subject "SportSphere SNS Test" \
  --message "SNS topic is configured correctly!" \
  --region us-east-1
```

---

## 4. Amazon DynamoDB Setup

You can initialize all three tables and Global Secondary Indexes automatically with `db_init.py`:

```bash
python3 db_init.py --region us-east-1
```

To create the tables **without** sample/demo data (recommended for clean production):
```bash
python3 db_init.py --region us-east-1 --skip-seed
```

### Optional: Verify Tables via AWS CLI
```bash
aws dynamodb list-tables --region us-east-1
aws dynamodb describe-table --table-name SportSphere_Events --region us-east-1 \
  --query "Table.{Status:TableStatus,BillingMode:BillingModeSummary.BillingMode,GSIs:GlobalSecondaryIndexes[].IndexName}"
```

Tables created:
- `SportSphere_Users` (PK: `user_id`, GSI: `email-index`)
- `SportSphere_Events` (PK: `event_id`, GSI: `organizer_id-index`)
- `SportSphere_Bookings` (PK: `booking_id`, GSIs: `user_id-index`, `event_id-index`)

All tables use `PAY_PER_REQUEST` (On-Demand) capacity with automatic scaling and zero idle cost.

---

## 5. EC2 Security Group Rules

Configure the EC2 Security Group (`sportsphere-web-sg`) with minimal open ports:

### Inbound Rules
| Type | Protocol | Port | Source | Purpose |
| --- | --- | --- | --- | --- |
| HTTP | TCP | `80` | `0.0.0.0/0` (and `::/0`) | Public web access via Nginx |
| HTTPS | TCP | `443` | `0.0.0.0/0` (and `::/0`) | TLS/SSL traffic (after Certbot/ALB) |
| SSH | TCP | `22` | `YOUR_PUBLIC_IP/32` | Restricted admin SSH access |

> **Do NOT expose port `5000` (Gunicorn/Flask) to the public internet.** Keep Gunicorn bound to `127.0.0.1:5000` (or a Unix socket) behind Nginx.

### Outbound Rules
| Type | Protocol | Port | Destination | Purpose |
| --- | --- | --- | --- | --- |
| HTTPS | TCP | `443` | `0.0.0.0/0` | AWS DynamoDB/SNS API calls & OS package updates |

*(For stricter VPC isolation, attach DynamoDB Gateway VPC Endpoint and SNS Interface Endpoint.)*

---

## 6. EC2 Ubuntu Deployment (Gunicorn + systemd + Nginx)

### 6.1 Launch EC2 Instance
- **AMI:** Ubuntu Server 22.04 LTS or 24.04 LTS (64-bit x86)
- **Instance Type:** `t3.small` (or `t3.micro` for free-tier demos)
- **IAM Role:** `SportSphereEC2Role`
- **Metadata:** Enforce **IMDSv2** (`HttpTokens = required`)
- **Security Group:** `sportsphere-web-sg`

### 6.2 Install System Dependencies
```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y python3 python3-venv python3-pip nginx git
```

### 6.3 Clone & Configure Application
```bash
sudo mkdir -p /opt/sportsphere
sudo chown $USER:$USER /opt/sportsphere
cd /opt/sportsphere

# Upload or git clone your SportSphere repository into /opt/sportsphere
# git clone <your-repo-url> .

python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

### 6.4 Create `.env` Configuration
```bash
cp .env.example .env
nano .env
```

Set production values (generate a strong random `SECRET_KEY`):
```bash
python3 -c "import secrets; print(secrets.token_hex(32))"
```

Example `/opt/sportsphere/.env`:
```env
SECRET_KEY=<generated-64-char-hex-secret>
FLASK_ENV=production
FLASK_DEBUG=false
SESSION_COOKIE_SECURE=false
AWS_REGION=us-east-1
SNS_TOPIC_ARN=arn:aws:sns:us-east-1:ACCOUNT_ID:SportSphere-Ticket-Notifications
USERS_TABLE=SportSphere_Users
EVENTS_TABLE=SportSphere_Events
BOOKINGS_TABLE=SportSphere_Bookings
MAX_TICKETS_PER_BOOKING=10
PORT=5000
```
> Set `SESSION_COOKIE_SECURE=true` once HTTPS (TLS) is enabled on Nginx or an Application Load Balancer.

Restrict permissions on `.env`:
```bash
chmod 600 /opt/sportsphere/.env
```

### 6.5 Initialize DynamoDB Tables (if not already run)
```bash
source /opt/sportsphere/venv/bin/activate
python db_init.py --region us-east-1
```

### 6.6 Create `systemd` Service for Gunicorn
Create `/etc/systemd/system/sportsphere.service`:

```bash
sudo tee /etc/systemd/system/sportsphere.service > /dev/null <<'EOF'
[Unit]
Description=SportSphere Gunicorn Application Server
After=network.target

[Service]
User=ubuntu
Group=www-data
WorkingDirectory=/opt/sportsphere
EnvironmentFile=/opt/sportsphere/.env
ExecStart=/opt/sportsphere/venv/bin/gunicorn \
  --workers 3 \
  --bind 127.0.0.1:5000 \
  --timeout 60 \
  --access-logfile - \
  --error-logfile - \
  app:app
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
```

Enable and start the service:
```bash
sudo systemctl daemon-reload
sudo systemctl enable --now sportsphere
sudo systemctl status sportsphere
```

### 6.7 Configure Nginx Reverse Proxy
Create `/etc/nginx/sites-available/sportsphere`:

```bash
sudo tee /etc/nginx/sites-available/sportsphere > /dev/null <<'EOF'
server {
    listen 80;
    server_name _;

    client_max_body_size 5M;

    location /static/ {
        alias /opt/sportsphere/static/;
        expires 7d;
        add_header Cache-Control "public, immutable";
    }

    location / {
        proxy_pass http://127.0.0.1:5000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_connect_timeout 30s;
        proxy_read_timeout 60s;
    }
}
EOF
```

Enable site and reload Nginx:
```bash
sudo ln -sf /etc/nginx/sites-available/sportsphere /etc/nginx/sites-enabled/sportsphere
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t
sudo systemctl restart nginx
```

### 6.8 Optional: Enable Free HTTPS with Let's Encrypt
If you have a domain name pointed at your EC2 Elastic IP:
```bash
sudo apt install -y certbot python3-certbot-nginx
sudo certbot --nginx -d your-domain.example.com
```
Then set `SESSION_COOKIE_SECURE=true` in `.env` and run `sudo systemctl restart sportsphere`.

---

## 7. Verification & Troubleshooting

### Check Service Health
```bash
curl -i http://127.0.0.1:5000/health
curl -i http://localhost/health
```
A healthy deployment returns HTTP `200` with `"status": "ok"` and both DynamoDB and SNS checks reporting `HEALTHY`.

### View Live Application Logs
```bash
sudo journalctl -u sportsphere -f
sudo tail -f /var/log/nginx/error.log
```

### Common Issues
| Issue | Cause | Fix |
| --- | --- | --- |
| `NO_CREDENTIALS` in `/health` | EC2 IAM Role not attached | Attach `SportSphereEC2Role` to the EC2 instance |
| `AccessDeniedException` on DynamoDB | Policy missing table/index ARN or wrong region | Confirm `AWS_REGION` and exact `ACCOUNT_ID` in `SportSphereAppPolicy` |
| `ResourceNotFoundException` | Tables not initialized in active region | Run `python db_init.py --region <AWS_REGION>` |
| SNS emails not arriving | Subscription still pending confirmation | Open confirmation email from AWS Notifications and confirm |
| `502 Bad Gateway` from Nginx | Gunicorn service stopped or crashed | Check `sudo systemctl status sportsphere` and `journalctl -u sportsphere` |
