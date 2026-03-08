# Credit Approval System

A production-ready REST API built with **Django 4**, **Django REST Framework**, **Celery**, **Redis**, and **PostgreSQL** — fully Dockerized.

---

## Architecture Overview

```
┌──────────┐   HTTP    ┌───────────────┐   ORM    ┌────────────┐
│  Client  │ ────────► │  Django/DRF   │ ────────► │ PostgreSQL │
└──────────┘           │  (Gunicorn)   │           └────────────┘
                       └───────┬───────┘
                               │ task.delay()
                       ┌───────▼───────┐   broker  ┌───────┐
                       │ Celery Worker │ ◄────────  │ Redis │
                       └───────────────┘           └───────┘
```

| Component     | Technology              | Purpose                              |
|---------------|-------------------------|--------------------------------------|
| Web API       | Django 4 + DRF          | REST endpoints                       |
| Database      | PostgreSQL 15           | Persistent storage                   |
| Task queue    | Celery 5 + Redis 7      | Background Excel ingestion           |
| Server        | Gunicorn                | Production WSGI server               |
| Container     | Docker + Docker Compose | One-command startup                  |

---

## Quick Start

### Prerequisites
- Docker ≥ 24
- Docker Compose v2 (`docker compose` — no hyphen)

### 1. Clone / place files
```bash
git clone <your-repo-url>
cd credit_approval
```

Make sure `data/customer_data.xlsx` and `data/loan_data.xlsx` exist (already included).

### 2. Start everything
```bash
docker compose up --build
```

This single command will:
1. Build the Docker image
2. Start PostgreSQL and Redis (with health checks)
3. Run Django migrations
4. **Ingest** customer and loan seed data via Celery background tasks
5. Start Gunicorn on port 8000
6. Start the Celery worker

### 3. Verify the server is running
```bash
curl http://localhost:8000/view-loans/1
```

---

## API Reference

All endpoints accept and return `application/json`.

### `POST /register`
Register a new customer. `approved_limit = round(36 × monthly_income, nearest lakh)`.

**Request**
```json
{
  "first_name": "Alice",
  "last_name":  "Smith",
  "age":        28,
  "monthly_income": 50000,
  "phone_number":   9876543210
}
```

**Response `201`**
```json
{
  "customer_id":    42,
  "name":           "Alice Smith",
  "age":            28,
  "monthly_income": 50000,
  "approved_limit": 1800000,
  "phone_number":   9876543210
}
```

---

### `POST /check-eligibility`
Compute credit score and return loan eligibility **without** persisting anything.

**Request**
```json
{
  "customer_id":   1,
  "loan_amount":   500000,
  "interest_rate": 10.0,
  "tenure":        24
}
```

**Response `200`**
```json
{
  "customer_id":            1,
  "approval":               true,
  "interest_rate":          10.0,
  "corrected_interest_rate": 10.0,
  "tenure":                 24,
  "monthly_installment":    23072.45
}
```

> **Rate correction:** If your credit score falls in the 30–50 band, the minimum allowed rate is 12%. In the 10–30 band it is 16%. If your requested rate is lower, `corrected_interest_rate` is raised to the slab minimum automatically.

---

### `POST /create-loan`
Evaluate eligibility and, if approved, persist the loan.

**Request** — same shape as `/check-eligibility`.

**Response `201` (approved)**
```json
{
  "loan_id":             105,
  "customer_id":         1,
  "loan_approved":       true,
  "message":             "Loan approved successfully.",
  "monthly_installment": 23072.45
}
```

**Response `200` (rejected)**
```json
{
  "loan_id":             null,
  "customer_id":         1,
  "loan_approved":       false,
  "message":             "Credit score too low (≤ 10). Loan cannot be approved.",
  "monthly_installment": null
}
```

---

### `GET /view-loan/<loan_id>`
Retrieve full details of a specific loan including nested customer info.

**Response `200`**
```json
{
  "loan_id": 105,
  "customer": {
    "customer_id":  1,
    "first_name":   "Aaron",
    "last_name":    "Garcia",
    "phone_number": 9629317944,
    "age":          63
  },
  "loan_amount":        500000,
  "interest_rate":      10.0,
  "monthly_installment": 23072.45,
  "tenure":             24
}
```

---

### `GET /view-loans/<customer_id>`
List all loans for a customer with remaining repayment count.

**Response `200`**
```json
[
  {
    "loan_id":             5930,
    "loan_amount":         900000,
    "interest_rate":       8.2,
    "monthly_installment": 15344,
    "repayments_left":     15
  }
]
```

---

## Credit Score Algorithm

Scores are computed out of **100** across four components:

| Component                     | Max Points | Logic                                                 |
|-------------------------------|-----------|-------------------------------------------------------|
| On-time EMI payment ratio     | 40        | `(EMIs paid on time / total EMIs) × 40`               |
| Number of past loans          | 20        | Starts at 20, −2 pts per additional loan beyond first |
| Loan activity in current year | 20        | 1–2 loans = 20 pts; 0 = 10 pts; >2 = diminishing     |
| Approved-volume utilisation   | 20        | ≤50% = 20 pts, ≤100% = 10 pts, >100% = 0 pts         |

**Hard rules (override score):**
- `current_debt > approved_limit` → score = 0
- `sum(current EMIs) > 50% of monthly salary` → loan rejected regardless of score
- No loan history → score = 50 (neutral)

**Approval slabs:**

| Credit Score | Decision                      |
|--------------|-------------------------------|
| > 50         | Approved at any rate          |
| 30–50        | Approved only if rate ≥ 12%   |
| 10–30        | Approved only if rate ≥ 16%   |
| ≤ 10         | Rejected                      |

---

## Compound Interest Formula

Monthly EMI uses the standard compound-interest annuity formula:

```
r   = annual_rate / (12 × 100)          # monthly rate
EMI = P × r × (1+r)^n / ((1+r)^n − 1)
```

---

## Running Tests

```bash
# Inside the running web container
docker compose exec web python manage.py test api --verbosity=2

# Or standalone (requires DB to be up)
docker compose run --rm web python manage.py test api
```

---

## Project Structure

```
credit_approval/
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
├── data/
│   ├── customer_data.xlsx
│   └── loan_data.xlsx
├── credit_approval/        # Django project package
│   ├── settings.py
│   ├── urls.py
│   ├── celery.py
│   └── wsgi.py
└── api/                    # Main application
    ├── models.py           # Customer, Loan ORM models
    ├── serializers.py      # DRF serializers
    ├── services.py         # Credit score & EMI business logic
    ├── tasks.py            # Celery ingestion workers
    ├── views.py            # API endpoint handlers
    ├── tests.py            # Unit + integration tests
    ├── migrations/
    └── management/
        └── commands/
            └── trigger_ingestion.py
```

---

## Environment Variables

| Variable             | Default                                    | Description                |
|----------------------|--------------------------------------------|----------------------------|
| `DATABASE_URL`       | `postgresql://credit_user:...@db/credit_db`| PostgreSQL connection URL  |
| `CELERY_BROKER_URL`  | `redis://redis:6379/0`                     | Redis broker URL           |
| `DJANGO_SECRET_KEY`  | (insecure default)                         | **Change in production!**  |
| `DJANGO_DEBUG`       | `True`                                     | Set `False` in production  |

---

## Stopping the Stack

```bash
docker compose down          # stop containers, keep volumes
docker compose down -v       # stop containers AND delete DB data
```
