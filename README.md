# TableWise – Restaurant Reservation and Ordering System

CS 5200 Database Management Systems, Fall 2026 – Group 7
Team: Xunming Zhu, Zikai Huang, Eric Luo, Qizhen Dong

TableWise is a web application on top of a MySQL 8 database. Diners search
restaurants, book tables, order takeout and write reviews. Restaurant managers
manage their menu, tables, reservations and orders. All data access goes
through the application, which runs SQL against the database and displays
the results.

## Tech stack
- Backend: Python 3, Flask, PyMySQL
- Frontend: Jinja2 templates + Bootstrap 5
- Database: MySQL 8.0 (hosted on a Google Cloud Compute Engine VM)

## Features
| Role | Features |
|---|---|
| Diner | Register / log in, search restaurants by name, city and cuisine, check free tables (stored procedure `sp_find_free_tables`), create / edit / cancel / delete reservations, place and pay for takeout orders, write / delete reviews, edit profile |
| Manager | Dashboard, edit restaurant info, manage menu (price, availability, new dishes, options), add / edit / delete tables, assign tables and change reservation status, update order status, read-only SQL console |
| Both | Reports (predefined Phase 4 queries with parameters) |

Database objects used by the app: 21 tables, views `v_restaurant_rating` and
`v_order_summary`, function `fn_order_total`, procedure `sp_find_free_tables`,
and triggers `trg_reservation_table_check`, `trg_order_item_modifier_check`,
`trg_payment_loyalty`.

Error handling: every write runs in a transaction. Invalid input, CHECK /
UNIQUE / foreign-key violations and trigger errors are rolled back and shown
to the user as readable messages.

## Project structure
```
tablewise-app/
├── app.py            # Flask routes (all backend logic)
├── db.py             # DB connection, query helpers, error messages
├── requirements.txt
├── .env.example      # DB settings template
└── templates/        # HTML pages (customer/, manager/, shared)
```

## Setup

### 1. Create the database
Run the Phase 4 scripts in MySQL Workbench (or the mysql client), in order:
1. `dbDDL.sql` – creates the `tablewise` database, tables, views, function, procedure, triggers
2. `dbDML.sql` – inserts sample data

If you use a non-root MySQL account and get error 1419 when creating the
function or triggers, run this once as root:
```sql
SET PERSIST log_bin_trust_function_creators = 1;
```

### 2. Install and configure the app
```bash
git clone <this-repo-url>
cd tablewise-app
python3 -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env              # then edit .env with your DB host, user and password
```

### 3. Run
```bash
source .env
python3 app.py
```
Open http://localhost:8080

## Demo accounts (from dbDML.sql)
| Role | E-mail |
|---|---|
| Diner | alice.wang@email.com |
| Diner | brian.lee@email.com |
| Manager (Sakura House) | kenji.tanaka@tablewise.com |
| Manager (Golden Dragon) | mei.zhang@tablewise.com |

Log in with the e-mail and choose the role (the schema has no password column;
see "Future improvements").

## Future improvements
- Password-based authentication (hashed passwords) and an admin role to approve restaurants
- Dine-in ordering by servers and table status in real time
- Deployment behind a production WSGI server (gunicorn) on App Engine