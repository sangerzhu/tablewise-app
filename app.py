"""TableWise - Restaurant Reservation and Ordering System
CS 5200 Phase 5 - Group 7

Flask web application on top of the TableWise MySQL database.
Two kinds of users log in with their e-mail:
  * Diners (Customer)   - search restaurants, book tables, order, review
  * Managers (Manager)  - run their restaurant: menu, tables, reservations, orders
Both can run the built-in reports and a read-only SQL console.
"""
import os
import re
from datetime import datetime
from decimal import Decimal
from functools import wraps

import pymysql
from flask import (Flask, abort, flash, redirect, render_template, request,
                   session, url_for)

from db import (close_conn, commit, execute, friendly_error, query, rollback,
                run_readonly)

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-secret-change-me")
app.teardown_appcontext(close_conn)

RES_STATUSES = ["pending", "confirmed", "completed", "cancelled", "no-show"]
ORDER_STATUSES = ["placed", "preparing", "ready", "completed", "cancelled"]
PAY_METHODS = ["card", "cash", "mobile"]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
class InputError(Exception):
    """Raised when a form value is invalid (checked before touching the DB)."""


def form_int(name, low=None, high=None, required=True):
    raw = request.form.get(name, "").strip()
    if raw == "":
        if required:
            raise InputError(f"'{name}' is required.")
        return None
    try:
        val = int(raw)
    except ValueError:
        raise InputError(f"'{name}' must be a whole number.")
    if low is not None and val < low or high is not None and val > high:
        raise InputError(f"'{name}' must be between {low} and {high}.")
    return val


def form_money(name, required=True):
    raw = request.form.get(name, "").strip()
    if raw == "":
        if required:
            raise InputError(f"'{name}' is required.")
        return Decimal("0")
    try:
        val = Decimal(raw)
    except Exception:
        raise InputError(f"'{name}' must be a number like 12.50.")
    if val < 0 or val > Decimal("99999"):
        raise InputError(f"'{name}' must be between 0 and 99999.")
    return val.quantize(Decimal("0.01"))


def form_text(name, max_len, required=True):
    val = request.form.get(name, "").strip()
    if required and not val:
        raise InputError(f"'{name}' is required.")
    if len(val) > max_len:
        raise InputError(f"'{name}' can be at most {max_len} characters.")
    return val or None


def form_datetime(name, future=False):
    raw = request.form.get(name, "").strip()
    try:
        val = datetime.strptime(raw, "%Y-%m-%dT%H:%M")
    except ValueError:
        raise InputError("Please pick a valid date and time.")
    if future and val <= datetime.now():
        raise InputError("The date and time must be in the future.")
    return val


def handle_errors(fallback_endpoint):
    """Decorator for POST actions: roll back and show a friendly message on
    any input or database error, then send the user back."""
    def deco(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except InputError as e:
                rollback()
                flash(str(e), "warning")
            except pymysql.MySQLError as e:
                rollback()
                flash(friendly_error(e), "danger")
            back = request.referrer or url_for(fallback_endpoint)
            return redirect(back)
        return wrapper
    return deco


def login_required(role=None):
    def deco(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if "user_id" not in session:
                flash("Please log in first.", "warning")
                return redirect(url_for("login"))
            if role and session.get("role") != role:
                abort(403)
            return fn(*args, **kwargs)
        return wrapper
    return deco


def my_restaurant_id():
    return session.get("restaurant_id")


@app.errorhandler(pymysql.MySQLError)
def db_error_page(e):
    rollback()
    return render_template("error.html", message=friendly_error(e)), 500


@app.errorhandler(403)
def forbidden(_e):
    return render_template("error.html", message="You do not have access to this page."), 403


@app.errorhandler(404)
def not_found(_e):
    return render_template("error.html", message="Page or record not found."), 404


@app.template_filter("dt")
def fmt_dt(v):
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M")
    return "" if v is None else v


@app.context_processor
def inject_now():
    return {"now_local": datetime.now().strftime("%Y-%m-%dT%H:%M")}


# ---------------------------------------------------------------------------
# Login / logout / register
# ---------------------------------------------------------------------------
@app.route("/")
def index():
    if session.get("role") == "manager":
        return redirect(url_for("manager_dashboard"))
    if session.get("role") == "customer":
        return redirect(url_for("restaurants"))
    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        role = request.form.get("role")
        if not email or role not in ("customer", "manager"):
            flash("Enter your e-mail and choose a role.", "warning")
            return render_template("login.html")
        try:
            if role == "customer":
                user = query("""SELECT p.person_id, p.first_name, p.last_name
                                  FROM Person p JOIN Customer c ON c.person_id = p.person_id
                                 WHERE LOWER(p.email) = %s""", (email,), one=True)
            else:
                user = query("""SELECT p.person_id, p.first_name, p.last_name,
                                       r.restaurant_id, r.name AS restaurant_name
                                  FROM Person p
                                  JOIN Manager m    ON m.person_id = p.person_id
                                  JOIN Restaurant r ON r.manager_id = m.person_id
                                 WHERE LOWER(p.email) = %s""", (email,), one=True)
        except pymysql.MySQLError as e:
            flash(friendly_error(e), "danger")
            return render_template("login.html")
        if not user:
            flash(f"No {role} account found for {email}.", "danger")
            return render_template("login.html")
        session.clear()
        session["user_id"] = user["person_id"]
        session["name"] = f"{user['first_name']} {user['last_name']}"
        session["role"] = role
        if role == "manager":
            session["restaurant_id"] = user["restaurant_id"]
            session["restaurant_name"] = user["restaurant_name"]
        flash(f"Welcome, {user['first_name']}!", "success")
        return redirect(url_for("index"))
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("login"))


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "GET":
        return render_template("register.html")
    try:
        first = form_text("first_name", 50)
        last = form_text("last_name", 50)
        email = form_text("email", 100).lower()
        phone = form_text("phone", 20, required=False)
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise InputError("Please enter a valid e-mail address.")
        # Person + Customer must be created together -> one transaction
        pid, _ = execute("INSERT INTO Person (first_name, last_name, email, phone) "
                         "VALUES (%s, %s, %s, %s)", (first, last, email, phone))
        execute("INSERT INTO Customer (person_id, loyalty_points, registered_date) "
                "VALUES (%s, 0, CURDATE())", (pid,))
        commit()
    except InputError as e:
        rollback()
        flash(str(e), "warning")
        return render_template("register.html")
    except pymysql.MySQLError as e:
        rollback()
        flash(friendly_error(e), "danger")
        return render_template("register.html")
    flash("Account created. You can log in now.", "success")
    return redirect(url_for("login"))


# ---------------------------------------------------------------------------
# Diner: restaurants
# ---------------------------------------------------------------------------
@app.route("/restaurants")
@login_required("customer")
def restaurants():
    name = request.args.get("name", "").strip()
    city = request.args.get("city", "")
    cuisine = request.args.get("cuisine", "")
    sql = """SELECT v.restaurant_id, v.name, v.city, v.avg_rating, v.review_count,
                    GROUP_CONCAT(rc.cuisine ORDER BY rc.cuisine SEPARATOR ', ') AS cuisines,
                    r.open_hours
               FROM v_restaurant_rating v
               JOIN Restaurant r ON r.restaurant_id = v.restaurant_id
               LEFT JOIN Restaurant_Cuisine rc ON rc.restaurant_id = v.restaurant_id
              WHERE v.status = 'active'"""
    args = []
    if name:
        sql += " AND v.name LIKE %s"
        args.append(f"%{name}%")
    if city:
        sql += " AND v.city = %s"
        args.append(city)
    if cuisine:
        sql += (" AND EXISTS (SELECT 1 FROM Restaurant_Cuisine x "
                "WHERE x.restaurant_id = v.restaurant_id AND x.cuisine = %s)")
        args.append(cuisine)
    sql += (" GROUP BY v.restaurant_id, v.name, v.city, v.avg_rating, v.review_count, r.open_hours"
            " ORDER BY v.avg_rating IS NULL, v.avg_rating DESC, v.name")
    rows = query(sql, args)
    cities = query("SELECT DISTINCT city FROM Restaurant WHERE status='active' ORDER BY city")
    cuisines = query("SELECT DISTINCT cuisine FROM Restaurant_Cuisine ORDER BY cuisine")
    return render_template("customer/restaurants.html", rows=rows, cities=cities,
                           cuisines=cuisines, f=request.args)


def menu_of(restaurant_id, only_available=False):
    sql = """SELECT mi.item_id, mi.name, mi.description, c.name AS category,
                    mi.is_vegetarian, rm.price, rm.is_available
               FROM Restaurant_Menu rm
               JOIN MenuItem mi ON mi.item_id = rm.item_id
               JOIN Category c  ON c.category_id = mi.category_id
              WHERE rm.restaurant_id = %s"""
    if only_available:
        sql += " AND rm.is_available = TRUE"
    sql += " ORDER BY c.name, mi.name"
    items = query(sql, (restaurant_id,))
    mods = query("""SELECT m.modifier_id, m.item_id, m.name, m.surcharge
                      FROM Modifier m
                      JOIN Restaurant_Menu rm ON rm.item_id = m.item_id
                     WHERE rm.restaurant_id = %s ORDER BY m.name""", (restaurant_id,))
    for it in items:
        it["modifiers"] = [m for m in mods if m["item_id"] == it["item_id"]]
    return items


@app.route("/restaurants/<int:rid>", methods=["GET", "POST"])
@login_required("customer")
def restaurant_detail(rid):
    r = query("""SELECT r.*, v.avg_rating, v.review_count
                   FROM Restaurant r JOIN v_restaurant_rating v ON v.restaurant_id = r.restaurant_id
                  WHERE r.restaurant_id = %s AND r.status = 'active'""", (rid,), one=True)
    if not r:
        abort(404)
    cuisines = query("SELECT cuisine FROM Restaurant_Cuisine WHERE restaurant_id=%s", (rid,))
    reviews = query("""SELECT rv.rating, rv.comment, rv.review_date,
                              CONCAT(p.first_name, ' ', LEFT(p.last_name, 1), '.') AS diner
                         FROM Review rv JOIN Person p ON p.person_id = rv.customer_id
                        WHERE rv.restaurant_id = %s
                        ORDER BY rv.review_date DESC""", (rid,))
    # Availability search -> stored procedure sp_find_free_tables
    free_tables, search = None, None
    if request.method == "POST":
        try:
            when = form_datetime("when", future=True)
            party = form_int("party_size", 1, 20)
            free_tables = query("CALL sp_find_free_tables(%s, %s, %s)", (rid, when, party))
            search = {"when": when.strftime("%Y-%m-%dT%H:%M"), "party_size": party}
            if not free_tables:
                flash("No free table for that time and party size. Try another time.", "warning")
        except InputError as e:
            flash(str(e), "warning")
    return render_template("customer/restaurant.html", r=r, cuisines=cuisines,
                           menu=menu_of(rid), reviews=reviews,
                           free_tables=free_tables, search=search)


# ---------------------------------------------------------------------------
# Diner: reservations (Create / Read / Update / Delete)
# ---------------------------------------------------------------------------
@app.route("/reservations/new", methods=["POST"])
@login_required("customer")
@handle_errors("restaurants")
def reservation_create():
    rid = form_int("restaurant_id")
    when = form_datetime("when", future=True)
    party = form_int("party_size", 1, 20)
    table_no = form_int("table_no", required=False)

    # Always re-check availability inside the transaction (stored procedure)
    free = query("CALL sp_find_free_tables(%s, %s, %s)", (rid, when, party))
    if not free:
        raise InputError(f"No table for {party} people is free at that time. "
                         "Please try another time or a smaller party.")
    if table_no is not None and table_no not in [t["table_no"] for t in free]:
        raise InputError(f"Table {table_no} was just taken. Please search again.")
    # With a table -> confirmed; without -> pending (manager picks a table later)
    status = "confirmed" if table_no is not None else "pending"

    res_id, _ = execute("""INSERT INTO Reservation (customer_id, restaurant_id,
                                   reserve_datetime, party_size, status)
                           VALUES (%s, %s, %s, %s, %s)""",
                        (session["user_id"], rid, when, party, status))
    if table_no is not None:
        execute("INSERT INTO Reservation_Table (reservation_id, restaurant_id, table_no) "
                "VALUES (%s, %s, %s)", (res_id, rid, table_no))
    commit()
    flash(f"Reservation #{res_id} created ({status}).", "success")
    return redirect(url_for("my_reservations"))


@app.route("/my/reservations")
@login_required("customer")
def my_reservations():
    rows = query("""SELECT rv.reservation_id, r.name AS restaurant, rv.restaurant_id,
                           rv.reserve_datetime, rv.party_size, rv.status, rv.created_at,
                           GROUP_CONCAT(rt.table_no ORDER BY rt.table_no) AS tables
                      FROM Reservation rv
                      JOIN Restaurant r ON r.restaurant_id = rv.restaurant_id
                      LEFT JOIN Reservation_Table rt ON rt.reservation_id = rv.reservation_id
                     WHERE rv.customer_id = %s
                     GROUP BY rv.reservation_id, r.name, rv.restaurant_id, rv.reserve_datetime,
                              rv.party_size, rv.status, rv.created_at
                     ORDER BY rv.reserve_datetime DESC""", (session["user_id"],))
    return render_template("customer/reservations.html", rows=rows)


def own_reservation(res_id):
    r = query("SELECT * FROM Reservation WHERE reservation_id=%s AND customer_id=%s",
              (res_id, session["user_id"]), one=True)
    if not r:
        abort(404)
    return r


@app.route("/my/reservations/<int:res_id>/edit", methods=["GET", "POST"])
@login_required("customer")
def reservation_edit(res_id):
    r = own_reservation(res_id)
    if r["status"] not in ("pending", "confirmed"):
        flash("Only pending or confirmed reservations can be changed.", "warning")
        return redirect(url_for("my_reservations"))
    if request.method == "POST":
        try:
            when = form_datetime("when", future=True)
            party = form_int("party_size", 1, 20)
            rid = r["restaurant_id"]
            # 1. Release the current table first, so it can be re-used by this
            #    same reservation (still inside the same transaction).
            execute("DELETE FROM Reservation_Table WHERE reservation_id=%s", (res_id,))
            # 2. Look for a table that fits the NEW time and party size.
            free = query("CALL sp_find_free_tables(%s, %s, %s)", (rid, when, party))
            if not free:
                # Nothing fits -> undo everything, the old booking stays as it was
                raise InputError(f"No table for {party} people is free at that time. "
                                 "Your reservation was not changed.")
            # 3. Take the smallest table that fits and keep the booking confirmed.
            table_no = free[0]["table_no"]
            execute("""UPDATE Reservation SET reserve_datetime=%s, party_size=%s,
                              status='confirmed' WHERE reservation_id=%s""",
                    (when, party, res_id))
            execute("INSERT INTO Reservation_Table (reservation_id, restaurant_id, table_no) "
                    "VALUES (%s, %s, %s)", (res_id, rid, table_no))
            commit()
            flash(f"Reservation #{res_id} updated - table {table_no} is reserved for you.",
                  "success")
            return redirect(url_for("my_reservations"))
        except InputError as e:
            rollback()
            flash(str(e), "warning")
        except pymysql.MySQLError as e:
            rollback()
            flash(friendly_error(e), "danger")
    # How many people can this booking hold?
    #  - max_capacity: the biggest table in the restaurant (hard upper limit)
    #  - max_free_now: the biggest table free at the booked time, counting the
    #    table this reservation already holds as free
    caps = query("""SELECT MAX(t.capacity) AS max_capacity,
                           MAX(CASE WHEN NOT EXISTS (
                                   SELECT 1 FROM Reservation_Table rt
                                     JOIN Reservation rv ON rv.reservation_id = rt.reservation_id
                                    WHERE rt.restaurant_id = t.restaurant_id
                                      AND rt.table_no = t.table_no
                                      AND rv.reservation_id <> %s
                                      AND rv.status NOT IN ('cancelled', 'no-show')
                                      AND rv.reserve_datetime < %s + INTERVAL r.dining_minutes MINUTE
                                      AND rv.reserve_datetime + INTERVAL r.dining_minutes MINUTE > %s)
                               THEN t.capacity END) AS max_free_now
                      FROM DiningTable t
                      JOIN Restaurant r ON r.restaurant_id = t.restaurant_id
                     WHERE t.restaurant_id = %s""",
                 (res_id, r["reserve_datetime"], r["reserve_datetime"], r["restaurant_id"]),
                 one=True)
    return render_template("customer/reservation_edit.html", r=r,
                           max_capacity=caps["max_capacity"] or 1,
                           max_free_now=caps["max_free_now"] or 0)


@app.route("/my/reservations/<int:res_id>/cancel", methods=["POST"])
@login_required("customer")
@handle_errors("my_reservations")
def reservation_cancel(res_id):
    r = own_reservation(res_id)
    if r["status"] not in ("pending", "confirmed"):
        raise InputError("This reservation can no longer be cancelled.")
    execute("UPDATE Reservation SET status='cancelled' WHERE reservation_id=%s", (res_id,))
    commit()
    flash(f"Reservation #{res_id} cancelled.", "info")
    return redirect(url_for("my_reservations"))


@app.route("/my/reservations/<int:res_id>/delete", methods=["POST"])
@login_required("customer")
@handle_errors("my_reservations")
def reservation_delete(res_id):
    r = own_reservation(res_id)
    if r["status"] not in ("pending", "cancelled"):
        raise InputError("Only pending or cancelled reservations can be deleted.")
    # Reservation_Table rows are removed by ON DELETE CASCADE
    execute("DELETE FROM Reservation WHERE reservation_id=%s", (res_id,))
    commit()
    flash(f"Reservation #{res_id} deleted.", "info")
    return redirect(url_for("my_reservations"))


# ---------------------------------------------------------------------------
# Diner: takeout orders + payment
# ---------------------------------------------------------------------------
@app.route("/restaurants/<int:rid>/order", methods=["GET", "POST"])
@login_required("customer")
def order_new(rid):
    r = query("SELECT restaurant_id, name FROM Restaurant WHERE restaurant_id=%s AND status='active'",
              (rid,), one=True)
    if not r:
        abort(404)
    menu = menu_of(rid, only_available=True)
    if request.method == "GET":
        return render_template("customer/order_new.html", r=r, menu=menu, methods=PAY_METHODS)
    try:
        pickup = form_datetime("pickup_time", future=True)
        method = request.form.get("method")
        if method not in PAY_METHODS:
            raise InputError("Choose a payment method.")
        tip = form_money("tip", required=False)
        lines = []
        for it in menu:
            qty = request.form.get(f"qty_{it['item_id']}", "0").strip() or "0"
            if not qty.isdigit() or int(qty) > 50:
                raise InputError(f"Quantity of {it['name']} must be 0-50.")
            if int(qty) > 0:
                mods = [int(m) for m in request.form.getlist(f"mod_{it['item_id']}")]
                lines.append((it, int(qty), mods, form_text(f"req_{it['item_id']}", 255, False)))
        if not lines:
            raise InputError("Add at least one item to the order.")

        # One transaction: Orders -> Order_Item -> Order_Item_Modifier -> Payment
        oid, _ = execute("""INSERT INTO Orders (customer_id, restaurant_id, order_type,
                                   status, pickup_time)
                            VALUES (%s, %s, 'takeout', 'placed', %s)""",
                         (session["user_id"], rid, pickup))
        for it, qty, mods, req in lines:
            # unit_price is copied from the current menu price (price snapshot)
            execute("""INSERT INTO Order_Item (order_id, item_id, quantity, unit_price, special_request)
                       SELECT %s, item_id, %s, price, %s FROM Restaurant_Menu
                        WHERE restaurant_id=%s AND item_id=%s AND is_available=TRUE""",
                    (oid, qty, req, rid, it["item_id"]))
            for mid in mods:      # trigger trg_order_item_modifier_check validates
                execute("INSERT INTO Order_Item_Modifier (order_id, item_id, modifier_id) "
                        "VALUES (%s, %s, %s)", (oid, it["item_id"], mid))
        total = query("SELECT fn_order_total(%s) AS t", (oid,), one=True)["t"]
        # trigger trg_payment_loyalty adds loyalty points
        execute("""INSERT INTO Payment (order_id, amount, tip, method, paid_at, status)
                   VALUES (%s, %s, %s, %s, NOW(), 'succeeded')""", (oid, total, tip, method))
        commit()
        flash(f"Order #{oid} placed and paid: ${total} (+ ${tip} tip). "
              f"You earned {int(total)} loyalty points.", "success")
        return redirect(url_for("order_detail", oid=oid))
    except InputError as e:
        rollback()
        flash(str(e), "warning")
    except pymysql.MySQLError as e:
        rollback()
        flash(friendly_error(e), "danger")
    return render_template("customer/order_new.html", r=r, menu=menu, methods=PAY_METHODS)


@app.route("/my/orders")
@login_required("customer")
def my_orders():
    rows = query("""SELECT o.order_id, r.name AS restaurant, o.order_time, o.order_type,
                           o.status, o.pickup_time, fn_order_total(o.order_id) AS total,
                           p.status AS payment_status, p.method
                      FROM Orders o
                      JOIN Restaurant r ON r.restaurant_id = o.restaurant_id
                      LEFT JOIN Payment p ON p.order_id = o.order_id
                     WHERE o.customer_id = %s
                     ORDER BY o.order_time DESC""", (session["user_id"],))
    return render_template("customer/orders.html", rows=rows)


def order_lines(oid):
    return query("""WITH extra AS (
                        SELECT oim.item_id,
                               GROUP_CONCAT(m.name ORDER BY m.name SEPARATOR ', ') AS modifiers,
                               SUM(m.surcharge) AS surcharge
                          FROM Order_Item_Modifier oim
                          JOIN Modifier m ON m.modifier_id = oim.modifier_id
                         WHERE oim.order_id = %s
                         GROUP BY oim.item_id)
                    SELECT mi.name AS item, oi.quantity, oi.unit_price, e.modifiers,
                           oi.special_request,
                           oi.quantity * (oi.unit_price + COALESCE(e.surcharge, 0)) AS line_price
                      FROM Order_Item oi
                      JOIN MenuItem mi ON mi.item_id = oi.item_id
                      LEFT JOIN extra e ON e.item_id = oi.item_id
                     WHERE oi.order_id = %s ORDER BY mi.name""", (oid, oid))


@app.route("/orders/<int:oid>")
@login_required()
def order_detail(oid):
    o = query("""SELECT o.*, r.name AS restaurant, fn_order_total(o.order_id) AS total,
                        CONCAT(pe.first_name, ' ', pe.last_name) AS diner,
                        p.amount, p.tip, p.method, p.status AS payment_status, p.paid_at
                   FROM Orders o
                   JOIN Restaurant r ON r.restaurant_id = o.restaurant_id
                   JOIN Person pe ON pe.person_id = o.customer_id
                   LEFT JOIN Payment p ON p.order_id = o.order_id
                  WHERE o.order_id = %s""", (oid,), one=True)
    if not o:
        abort(404)
    # Diners see only their own orders, managers only their restaurant's
    if session["role"] == "customer" and o["customer_id"] != session["user_id"]:
        abort(403)
    if session["role"] == "manager" and o["restaurant_id"] != my_restaurant_id():
        abort(403)
    return render_template("order_detail.html", o=o, lines=order_lines(oid),
                           statuses=ORDER_STATUSES)


@app.route("/my/orders/<int:oid>/cancel", methods=["POST"])
@login_required("customer")
@handle_errors("my_orders")
def order_cancel(oid):
    o = query("SELECT status FROM Orders WHERE order_id=%s AND customer_id=%s",
              (oid, session["user_id"]), one=True)
    if not o:
        abort(404)
    if o["status"] != "placed":
        raise InputError("Only orders that are still 'placed' can be cancelled.")
    execute("UPDATE Orders SET status='cancelled' WHERE order_id=%s", (oid,))
    execute("UPDATE Payment SET status='refunded' WHERE order_id=%s AND status='succeeded'", (oid,))
    commit()
    flash(f"Order #{oid} cancelled and refunded.", "info")
    return redirect(url_for("my_orders"))


# ---------------------------------------------------------------------------
# Diner: profile and reviews
# ---------------------------------------------------------------------------
@app.route("/my/profile", methods=["GET", "POST"])
@login_required("customer")
def profile():
    uid = session["user_id"]
    if request.method == "POST":
        try:
            first = form_text("first_name", 50)
            last = form_text("last_name", 50)
            phone = form_text("phone", 20, required=False)
            execute("UPDATE Person SET first_name=%s, last_name=%s, phone=%s WHERE person_id=%s",
                    (first, last, phone, uid))
            commit()
            session["name"] = f"{first} {last}"
            flash("Profile updated.", "success")
        except InputError as e:
            rollback()
            flash(str(e), "warning")
        except pymysql.MySQLError as e:
            rollback()
            flash(friendly_error(e), "danger")
    me = query("""SELECT p.*, c.loyalty_points, c.registered_date
                    FROM Person p JOIN Customer c ON c.person_id = p.person_id
                   WHERE p.person_id = %s""", (uid,), one=True)
    reviews = query("""SELECT rv.review_id, r.name AS restaurant, rv.rating, rv.comment, rv.review_date
                         FROM Review rv JOIN Restaurant r ON r.restaurant_id = rv.restaurant_id
                        WHERE rv.customer_id = %s ORDER BY rv.review_date DESC""", (uid,))
    return render_template("customer/profile.html", me=me, reviews=reviews)


@app.route("/reviews/new", methods=["POST"])
@login_required("customer")
@handle_errors("restaurants")
def review_create():
    rid = form_int("restaurant_id")
    rating = form_int("rating", 1, 5)
    comment = form_text("comment", 500, required=False)
    # UNIQUE (customer_id, restaurant_id, review_date) -> one review per day
    execute("""INSERT INTO Review (customer_id, restaurant_id, rating, comment, review_date)
               VALUES (%s, %s, %s, %s, CURDATE())""", (session["user_id"], rid, rating, comment))
    commit()
    flash("Thanks for your review!", "success")
    return redirect(url_for("restaurant_detail", rid=rid))


@app.route("/reviews/<int:review_id>/delete", methods=["POST"])
@login_required("customer")
@handle_errors("profile")
def review_delete(review_id):
    _, n = execute("DELETE FROM Review WHERE review_id=%s AND customer_id=%s",
                   (review_id, session["user_id"]))
    commit()
    flash("Review deleted." if n else "Review not found.", "info")
    return redirect(url_for("profile"))


# ---------------------------------------------------------------------------
# Manager: dashboard and restaurant info
# ---------------------------------------------------------------------------
@app.route("/manager", methods=["GET", "POST"])
@login_required("manager")
def manager_dashboard():
    rid = my_restaurant_id()
    if request.method == "POST":
        try:
            phone = form_text("phone", 20, required=False)
            hours = form_text("open_hours", 50, required=False)
            minutes = form_int("dining_minutes", 15, 300)
            execute("UPDATE Restaurant SET phone=%s, open_hours=%s, dining_minutes=%s "
                    "WHERE restaurant_id=%s", (phone, hours, minutes, rid))
            commit()
            flash("Restaurant information updated.", "success")
        except InputError as e:
            rollback()
            flash(str(e), "warning")
        except pymysql.MySQLError as e:
            rollback()
            flash(friendly_error(e), "danger")
    r = query("""SELECT r.*, v.avg_rating, v.review_count
                   FROM Restaurant r JOIN v_restaurant_rating v ON v.restaurant_id = r.restaurant_id
                  WHERE r.restaurant_id=%s""", (rid,), one=True)
    stats = query("""SELECT
          (SELECT COUNT(*) FROM DiningTable WHERE restaurant_id=%s) AS tables,
          (SELECT COUNT(*) FROM Restaurant_Menu WHERE restaurant_id=%s) AS menu_items,
          (SELECT COUNT(*) FROM Reservation WHERE restaurant_id=%s
              AND status IN ('pending','confirmed') AND reserve_datetime >= NOW()) AS upcoming,
          (SELECT COUNT(*) FROM Reservation WHERE restaurant_id=%s AND status='pending') AS pending,
          (SELECT COUNT(*) FROM Orders WHERE restaurant_id=%s
              AND status IN ('placed','preparing','ready')) AS open_orders,
          (SELECT COALESCE(SUM(p.amount),0) FROM Payment p JOIN Orders o ON o.order_id=p.order_id
            WHERE o.restaurant_id=%s AND p.status='succeeded') AS revenue""",
                  (rid,) * 6, one=True)
    staff = query("""SELECT p.first_name, p.last_name, s.employee_no,
                            CASE WHEN m.person_id IS NOT NULL THEN 'Manager'
                                 WHEN sv.person_id IS NOT NULL THEN 'Server'
                                 WHEN c.person_id IS NOT NULL THEN 'Chef' END AS role,
                            COALESCE(sv.section, c.specialty, m.management_level) AS detail
                       FROM Staff s JOIN Person p ON p.person_id = s.person_id
                       LEFT JOIN Manager m ON m.person_id = s.person_id
                       LEFT JOIN Server sv ON sv.person_id = s.person_id
                       LEFT JOIN Chef c ON c.person_id = s.person_id
                      WHERE s.restaurant_id=%s ORDER BY role, p.last_name""", (rid,))
    return render_template("manager/dashboard.html", r=r, stats=stats, staff=staff)


# ---------------------------------------------------------------------------
# Manager: menu
# ---------------------------------------------------------------------------
@app.route("/manager/menu")
@login_required("manager")
def manager_menu():
    rid = my_restaurant_id()
    others = query("""SELECT mi.item_id, mi.name, c.name AS category FROM MenuItem mi
                        JOIN Category c ON c.category_id = mi.category_id
                       WHERE mi.item_id NOT IN (SELECT item_id FROM Restaurant_Menu
                                                 WHERE restaurant_id=%s)
                       ORDER BY mi.name""", (rid,))
    categories = query("SELECT category_id, name FROM Category ORDER BY name")
    return render_template("manager/menu.html", menu=menu_of(rid), others=others,
                           categories=categories)


@app.route("/manager/menu/add", methods=["POST"])
@login_required("manager")
@handle_errors("manager_menu")
def menu_add_existing():
    item_id = form_int("item_id")
    price = form_money("price")
    execute("INSERT INTO Restaurant_Menu (restaurant_id, item_id, price, is_available) "
            "VALUES (%s, %s, %s, TRUE)", (my_restaurant_id(), item_id, price))
    commit()
    flash("Item added to your menu.", "success")
    return redirect(url_for("manager_menu"))


@app.route("/manager/menu/create", methods=["POST"])
@login_required("manager")
@handle_errors("manager_menu")
def menu_create_item():
    name = form_text("name", 100)
    desc = form_text("description", 255, required=False)
    cat = form_int("category_id")
    veg = request.form.get("is_vegetarian") == "on"
    price = form_money("price")
    item_id, _ = execute("INSERT INTO MenuItem (name, description, category_id, is_vegetarian) "
                         "VALUES (%s, %s, %s, %s)", (name, desc, cat, veg))
    execute("INSERT INTO Restaurant_Menu (restaurant_id, item_id, price, is_available) "
            "VALUES (%s, %s, %s, TRUE)", (my_restaurant_id(), item_id, price))
    commit()
    flash(f"New dish '{name}' created and added to your menu.", "success")
    return redirect(url_for("manager_menu"))


@app.route("/manager/menu/<int:item_id>/update", methods=["POST"])
@login_required("manager")
@handle_errors("manager_menu")
def menu_update(item_id):
    price = form_money("price")
    available = request.form.get("is_available") == "on"
    _, n = execute("UPDATE Restaurant_Menu SET price=%s, is_available=%s "
                   "WHERE restaurant_id=%s AND item_id=%s",
                   (price, available, my_restaurant_id(), item_id))
    commit()
    flash("Menu item updated." if n else "Nothing changed.", "success" if n else "info")
    return redirect(url_for("manager_menu"))


@app.route("/manager/menu/<int:item_id>/remove", methods=["POST"])
@login_required("manager")
@handle_errors("manager_menu")
def menu_remove(item_id):
    execute("DELETE FROM Restaurant_Menu WHERE restaurant_id=%s AND item_id=%s",
            (my_restaurant_id(), item_id))
    commit()
    flash("Item removed from your menu (past orders keep their prices).", "info")
    return redirect(url_for("manager_menu"))


@app.route("/manager/menu/<int:item_id>/modifier", methods=["POST"])
@login_required("manager")
@handle_errors("manager_menu")
def modifier_add(item_id):
    name = form_text("name", 50)
    surcharge = form_money("surcharge")
    execute("INSERT INTO Modifier (item_id, name, surcharge) VALUES (%s, %s, %s)",
            (item_id, name, surcharge))
    commit()
    flash(f"Option '{name}' added.", "success")
    return redirect(url_for("manager_menu"))


# ---------------------------------------------------------------------------
# Manager: dining tables
# ---------------------------------------------------------------------------
@app.route("/manager/tables")
@login_required("manager")
def manager_tables():
    rows = query("""SELECT t.table_no, t.capacity, t.location,
                           (SELECT COUNT(*) FROM Reservation_Table rt
                             WHERE rt.restaurant_id = t.restaurant_id
                               AND rt.table_no = t.table_no) AS times_booked
                      FROM DiningTable t WHERE t.restaurant_id=%s ORDER BY t.table_no""",
                 (my_restaurant_id(),))
    return render_template("manager/tables.html", rows=rows)


@app.route("/manager/tables/add", methods=["POST"])
@login_required("manager")
@handle_errors("manager_tables")
def table_add():
    no = form_int("table_no", 1, 999)
    cap = form_int("capacity")         # CHECK (capacity > 0) is enforced by the DB
    loc = form_text("location", 30, required=False)
    execute("INSERT INTO DiningTable (restaurant_id, table_no, capacity, location) "
            "VALUES (%s, %s, %s, %s)", (my_restaurant_id(), no, cap, loc))
    commit()
    flash(f"Table {no} added.", "success")
    return redirect(url_for("manager_tables"))


@app.route("/manager/tables/<int:no>/update", methods=["POST"])
@login_required("manager")
@handle_errors("manager_tables")
def table_update(no):
    cap = form_int("capacity")
    loc = form_text("location", 30, required=False)
    execute("UPDATE DiningTable SET capacity=%s, location=%s WHERE restaurant_id=%s AND table_no=%s",
            (cap, loc, my_restaurant_id(), no))
    commit()
    flash(f"Table {no} updated.", "success")
    return redirect(url_for("manager_tables"))


@app.route("/manager/tables/<int:no>/delete", methods=["POST"])
@login_required("manager")
@handle_errors("manager_tables")
def table_delete(no):
    # Fails with error 1451 if reservations or orders still use the table
    execute("DELETE FROM DiningTable WHERE restaurant_id=%s AND table_no=%s",
            (my_restaurant_id(), no))
    commit()
    flash(f"Table {no} deleted.", "info")
    return redirect(url_for("manager_tables"))


# ---------------------------------------------------------------------------
# Manager: reservations
# ---------------------------------------------------------------------------
@app.route("/manager/reservations")
@login_required("manager")
def manager_reservations():
    rid = my_restaurant_id()
    day = request.args.get("day", "")
    status = request.args.get("status", "")
    sql = """SELECT rv.reservation_id, rv.reserve_datetime, rv.party_size, rv.status,
                    CONCAT(p.first_name, ' ', p.last_name) AS diner, p.phone,
                    GROUP_CONCAT(rt.table_no ORDER BY rt.table_no) AS tables
               FROM Reservation rv
               JOIN Person p ON p.person_id = rv.customer_id
               LEFT JOIN Reservation_Table rt ON rt.reservation_id = rv.reservation_id
              WHERE rv.restaurant_id = %s"""
    args = [rid]
    if day:
        sql += " AND DATE(rv.reserve_datetime) = %s"
        args.append(day)
    if status:
        sql += " AND rv.status = %s"
        args.append(status)
    sql += """ GROUP BY rv.reservation_id, rv.reserve_datetime, rv.party_size, rv.status,
                        p.first_name, p.last_name, p.phone
               ORDER BY rv.reserve_datetime DESC"""
    rows = query(sql, args)
    # Free tables for each pending reservation (stored procedure)
    for row in rows:
        row["free"] = []
        if row["status"] in ("pending", "confirmed") and not row["tables"]:
            row["free"] = query("CALL sp_find_free_tables(%s, %s, %s)",
                                (rid, row["reserve_datetime"], row["party_size"]))
    all_tables = query("SELECT table_no, capacity FROM DiningTable WHERE restaurant_id=%s "
                       "ORDER BY table_no", (rid,))
    return render_template("manager/reservations.html", rows=rows, statuses=RES_STATUSES,
                           all_tables=all_tables, f=request.args)


def my_reservation(res_id):
    r = query("SELECT * FROM Reservation WHERE reservation_id=%s AND restaurant_id=%s",
              (res_id, my_restaurant_id()), one=True)
    if not r:
        abort(404)
    return r


@app.route("/manager/reservations/<int:res_id>/status", methods=["POST"])
@login_required("manager")
@handle_errors("manager_reservations")
def reservation_set_status(res_id):
    my_reservation(res_id)
    status = request.form.get("status")
    execute("UPDATE Reservation SET status=%s WHERE reservation_id=%s", (status, res_id))
    commit()   # CHECK constraint rejects any status not in the allowed list
    flash(f"Reservation #{res_id} is now '{status}'.", "success")
    return redirect(request.referrer or url_for("manager_reservations"))


@app.route("/manager/reservations/<int:res_id>/assign", methods=["POST"])
@login_required("manager")
@handle_errors("manager_reservations")
def reservation_assign(res_id):
    my_reservation(res_id)
    table_no = form_int("table_no")
    restaurant_id = form_int("restaurant_id", required=False) or my_restaurant_id()
    # trigger trg_reservation_table_check rejects tables of another restaurant
    execute("INSERT INTO Reservation_Table (reservation_id, restaurant_id, table_no) "
            "VALUES (%s, %s, %s)", (res_id, restaurant_id, table_no))
    execute("UPDATE Reservation SET status='confirmed' WHERE reservation_id=%s "
            "AND status='pending'", (res_id,))
    commit()
    flash(f"Table {table_no} assigned to reservation #{res_id}.", "success")
    return redirect(request.referrer or url_for("manager_reservations"))


@app.route("/manager/reservations/<int:res_id>/unassign", methods=["POST"])
@login_required("manager")
@handle_errors("manager_reservations")
def reservation_unassign(res_id):
    my_reservation(res_id)
    execute("DELETE FROM Reservation_Table WHERE reservation_id=%s", (res_id,))
    execute("UPDATE Reservation SET status='pending' WHERE reservation_id=%s "
            "AND status='confirmed'", (res_id,))
    commit()
    flash(f"Tables released from reservation #{res_id}.", "info")
    return redirect(request.referrer or url_for("manager_reservations"))


# ---------------------------------------------------------------------------
# Manager: orders
# ---------------------------------------------------------------------------
@app.route("/manager/orders")
@login_required("manager")
def manager_orders():
    status = request.args.get("status", "")
    sql = """SELECT o.order_id, o.order_time, o.order_type, o.status, o.table_no,
                    o.pickup_time, CONCAT(p.first_name, ' ', p.last_name) AS diner,
                    fn_order_total(o.order_id) AS total, pay.status AS payment_status
               FROM Orders o
               JOIN Person p ON p.person_id = o.customer_id
               LEFT JOIN Payment pay ON pay.order_id = o.order_id
              WHERE o.restaurant_id = %s"""
    args = [my_restaurant_id()]
    if status:
        sql += " AND o.status = %s"
        args.append(status)
    sql += " ORDER BY o.order_time DESC"
    return render_template("manager/orders.html", rows=query(sql, args),
                           statuses=ORDER_STATUSES, f=request.args)


@app.route("/manager/orders/<int:oid>/status", methods=["POST"])
@login_required("manager")
@handle_errors("manager_orders")
def order_set_status(oid):
    status = request.form.get("status")
    _, n = execute("UPDATE Orders SET status=%s WHERE order_id=%s AND restaurant_id=%s",
                   (status, oid, my_restaurant_id()))
    commit()
    if not n:
        raise InputError("Order not found or status unchanged.")
    flash(f"Order #{oid} is now '{status}'.", "success")
    return redirect(request.referrer or url_for("manager_orders"))


# ---------------------------------------------------------------------------
# Reports (predefined queries from Phase 4) and read-only SQL console
# ---------------------------------------------------------------------------
REPORTS = {
    "top_rated": {
        "title": "Top-rated restaurants (recent reviews)",
        "params": [("since", "Reviews since", "date", "2026-05-23"),
                   ("min_reviews", "Min. number of reviews", "number", "2"),
                   ("min_avg", "Min. average rating", "number", "3.5")],
        "sql": """SELECT r.restaurant_id, r.name, ROUND(AVG(rv.rating), 2) AS avg_rating,
                         COUNT(*) AS review_count
                    FROM Review rv JOIN Restaurant r ON r.restaurant_id = rv.restaurant_id
                   WHERE rv.review_date >= %(since)s
                   GROUP BY r.restaurant_id, r.name
                  HAVING AVG(rv.rating) >= %(min_avg)s AND COUNT(*) >= %(min_reviews)s
                   ORDER BY avg_rating DESC, review_count DESC""",
    },
    "item_revenue": {
        "title": "Best-selling menu items by revenue (incl. modifiers)",
        "params": [("start", "From", "date", "2026-10-01"),
                   ("end", "Before", "date", "2026-12-31"),
                   ("min_revenue", "Min. revenue ($)", "number", "30")],
        "sql": """WITH extra AS (
                      SELECT oim.order_id, oim.item_id, SUM(m.surcharge) AS surcharge
                        FROM Order_Item_Modifier oim JOIN Modifier m ON m.modifier_id = oim.modifier_id
                       GROUP BY oim.order_id, oim.item_id)
                  SELECT mi.item_id, mi.name AS item_name, c.name AS category,
                         COUNT(DISTINCT o.order_id) AS num_orders, SUM(oi.quantity) AS units_sold,
                         SUM(oi.quantity * (oi.unit_price + COALESCE(e.surcharge, 0))) AS revenue
                    FROM Orders o
                    JOIN Order_Item oi ON oi.order_id = o.order_id
                    JOIN MenuItem mi ON mi.item_id = oi.item_id
                    JOIN Category c ON c.category_id = mi.category_id
                    LEFT JOIN extra e ON e.order_id = oi.order_id AND e.item_id = oi.item_id
                   WHERE o.status <> 'cancelled'
                     AND o.order_time >= %(start)s AND o.order_time < %(end)s
                   GROUP BY mi.item_id, mi.name, c.name
                  HAVING revenue >= %(min_revenue)s
                   ORDER BY revenue DESC""",
    },
    "monthly_revenue": {
        "title": "Monthly revenue per restaurant vs. platform total",
        "params": [("year", "Year", "number", "2026")],
        "sql": """WITH paid AS (
                      SELECT o.restaurant_id, DATE_FORMAT(p.paid_at, '%%Y-%%m') AS month, p.amount
                        FROM Payment p JOIN Orders o ON o.order_id = p.order_id
                       WHERE p.status = 'succeeded' AND YEAR(p.paid_at) = %(year)s)
                  SELECT pr.month, r.name AS restaurant, pr.revenue, pt.platform_total
                    FROM (SELECT restaurant_id, month, SUM(amount) AS revenue
                            FROM paid GROUP BY restaurant_id, month) pr
                    JOIN (SELECT month, SUM(amount) AS platform_total
                            FROM paid GROUP BY month) pt ON pt.month = pr.month
                    JOIN Restaurant r ON r.restaurant_id = pr.restaurant_id
                   ORDER BY pr.month, pr.revenue DESC""",
    },
    "silent_diners": {
        "title": "Diners who booked many restaurants but never reviewed",
        "params": [("min_restaurants", "Min. restaurants booked", "number", "3")],
        "sql": """SELECT p.person_id, p.first_name, p.last_name, p.email,
                         COUNT(DISTINCT rv.restaurant_id) AS restaurants_booked
                    FROM Person p
                    JOIN Customer c ON c.person_id = p.person_id
                    JOIN Reservation rv ON rv.customer_id = c.person_id
                   WHERE NOT EXISTS (SELECT 1 FROM Review w WHERE w.customer_id = c.person_id)
                   GROUP BY p.person_id, p.first_name, p.last_name, p.email
                  HAVING COUNT(DISTINCT rv.restaurant_id) >= %(min_restaurants)s
                   ORDER BY restaurants_booked DESC, p.last_name""",
    },
    "free_restaurants": {
        "title": "Restaurants with a free table (by city, cuisine, time, party)",
        "params": [("city", "City", "text", "San Jose"),
                   ("cuisine", "Cuisine", "text", "Japanese"),
                   ("at", "Date & time", "datetime-local", "2026-11-28T19:00"),
                   ("party", "Party size", "number", "4")],
        "sql": """WITH free_tables AS (
                      SELECT t.restaurant_id, COUNT(*) AS free_tables
                        FROM DiningTable t JOIN Restaurant r ON r.restaurant_id = t.restaurant_id
                       WHERE t.capacity >= %(party)s
                         AND NOT EXISTS (
                             SELECT 1 FROM Reservation_Table rt
                               JOIN Reservation rv ON rv.reservation_id = rt.reservation_id
                              WHERE rt.restaurant_id = t.restaurant_id AND rt.table_no = t.table_no
                                AND rv.status NOT IN ('cancelled', 'no-show')
                                AND rv.reserve_datetime < %(at)s + INTERVAL r.dining_minutes MINUTE
                                AND rv.reserve_datetime + INTERVAL r.dining_minutes MINUTE > %(at)s)
                       GROUP BY t.restaurant_id)
                  SELECT r.restaurant_id, r.name, v.avg_rating, f.free_tables
                    FROM Restaurant r
                    JOIN Restaurant_Cuisine rc ON rc.restaurant_id = r.restaurant_id
                    JOIN free_tables f ON f.restaurant_id = r.restaurant_id
                    JOIN v_restaurant_rating v ON v.restaurant_id = r.restaurant_id
                   WHERE r.status = 'active' AND r.city = %(city)s AND rc.cuisine = %(cuisine)s
                   ORDER BY v.avg_rating DESC""",
    },
    "order_summary": {
        "title": "All orders (view v_order_summary)",
        "params": [],
        "sql": "SELECT * FROM v_order_summary ORDER BY order_time DESC",
    },
}


@app.route("/reports", methods=["GET", "POST"])
@login_required("manager")
def reports():
    key = request.values.get("report")
    result = None
    if key in REPORTS:
        rep = REPORTS[key]
        params = {}
        for name, _label, typ, default in rep["params"]:
            val = request.values.get(name, default).strip()
            if typ == "datetime-local":
                val = val.replace("T", " ")
            params[name] = val
        try:
            rows = query(rep["sql"], params)
            cols = list(rows[0].keys()) if rows else []
            result = {"key": key, "title": rep["title"], "cols": cols, "rows": rows,
                      "sql": rep["sql"]}
        except pymysql.MySQLError as e:
            flash(friendly_error(e), "danger")
    return render_template("reports.html", reports=REPORTS, result=result, values=request.values)


ALLOWED_SQL = re.compile(r"^\s*(SELECT|WITH|SHOW|DESCRIBE|DESC|EXPLAIN)\b", re.I)


@app.route("/sql", methods=["GET", "POST"])
@login_required("manager")
def sql_console():
    sql, cols, rows = "", None, None
    if request.method == "POST":
        sql = request.form.get("sql", "").strip().rstrip(";").strip()
        if not sql:
            flash("Type a query first.", "warning")
        elif ";" in sql:
            flash("Only one statement at a time is allowed.", "warning")
        elif not ALLOWED_SQL.match(sql):
            flash("The console is read-only: only SELECT, WITH, SHOW, DESCRIBE and "
                  "EXPLAIN are allowed.", "warning")
        else:
            try:
                cols, rows = run_readonly(sql)
                flash(f"{len(rows)} row(s) returned"
                      + (" (first 500 shown)" if len(rows) == 500 else "") + ".", "success")
            except pymysql.MySQLError as e:
                flash(friendly_error(e), "danger")
    tables = query("SHOW FULL TABLES")
    return render_template("sql.html", sql=sql, cols=cols, rows=rows, tables=tables)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "8080")), debug=True)