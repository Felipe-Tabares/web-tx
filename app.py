"""
ERP Universidad - Sistemas Transaccionales Lab 1
Demonstrates ACID properties with SQLite transactions.
Universidad Manuela Beltran - 2026
"""

import sqlite3
import os
import hashlib
import secrets
from datetime import datetime
from functools import wraps
from flask import (
    Flask, render_template, request, redirect, url_for,
    session, flash, jsonify, g
)

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', secrets.token_hex(32))

# Vercel serverless: /tmp is the only writable directory
# Local dev: use current directory
if os.environ.get('VERCEL'):
    DB_PATH = '/tmp/erp.db'
else:
    DB_PATH = os.path.join(os.path.dirname(__file__), 'erp.db')

# =============================================================================
# DATABASE
# =============================================================================

def get_db():
    """Get database connection with WAL mode for concurrency"""
    if 'db' not in g:
        # Auto-init on cold start (Vercel /tmp is ephemeral)
        if not os.path.exists(DB_PATH):
            init_db()
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA journal_mode=WAL")
        g.db.execute("PRAGMA foreign_keys=ON")
    return g.db


@app.teardown_appcontext
def close_db(exception):
    db = g.pop('db', None)
    if db is not None:
        db.close()


def init_db():
    """Create tables and seed data"""
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA foreign_keys=ON")

    conn.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        password TEXT NOT NULL,
        role TEXT DEFAULT 'user',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS students (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL,
        program TEXT NOT NULL,
        semester INTEGER CHECK (semester BETWEEN 1 AND 10),
        status TEXT DEFAULT 'active',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS products (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL,
        price REAL NOT NULL CHECK (price >= 0),
        stock INTEGER NOT NULL CHECK (stock >= 0),
        status TEXT DEFAULT 'available',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS invoices (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        invoice_number TEXT UNIQUE NOT NULL,
        invoice_date DATE DEFAULT (date('now')),
        student_id INTEGER REFERENCES students(id),
        product_id INTEGER REFERENCES products(id),
        quantity INTEGER NOT NULL CHECK (quantity > 0),
        total REAL NOT NULL,
        status TEXT DEFAULT 'paid',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        operation TEXT NOT NULL,
        table_name TEXT,
        description TEXT,
        status TEXT,
        acid_property TEXT
    );
    """)

    # Seed data if empty
    cursor = conn.execute("SELECT COUNT(*) FROM users")
    if cursor.fetchone()[0] == 0:
        pw = hashlib.sha256("admin123".encode()).hexdigest()
        conn.execute("INSERT INTO users (username, password, role) VALUES (?, ?, ?)",
                     ("admin", pw, "admin"))
        conn.execute("INSERT INTO users (username, password, role) VALUES (?, ?, ?)",
                     ("secretaria", pw, "secretary"))

        conn.executemany("INSERT INTO students (code, name, program, semester) VALUES (?, ?, ?, ?)", [
            ("EST-001", "Juan Perez", "Ingenieria de Sistemas", 6),
            ("EST-002", "Maria Garcia", "Ingenieria Industrial", 4),
            ("EST-003", "Carlos Lopez", "Administracion de Empresas", 7),
            ("EST-004", "Ana Rodriguez", "Contaduria Publica", 5),
            ("EST-005", "Luis Martinez", "Ingenieria de Sistemas", 8),
        ])

        conn.executemany("INSERT INTO products (code, name, price, stock) VALUES (?, ?, ?, ?)", [
            ("PROD-001", "Matricula Semestre", 2500000, 100),
            ("PROD-002", "Certificado de Notas", 25000, 50),
            ("PROD-003", "Carne Estudiantil", 15000, 30),
            ("PROD-004", "Libro Biblioteca", 80000, 20),
            ("PROD-005", "Diploma de Grado", 150000, 10),
        ])

        conn.execute("""INSERT INTO transactions (operation, table_name, description, status, acid_property)
                        VALUES ('INIT', 'ALL', 'Database initialized with seed data', 'COMMIT', 'Durability')""")
        conn.commit()

    conn.close()


def log_transaction(db, operation, table_name, description, status, acid_property):
    """Log a transaction event to the audit trail"""
    db.execute(
        "INSERT INTO transactions (operation, table_name, description, status, acid_property) VALUES (?, ?, ?, ?, ?)",
        (operation, table_name, description, status, acid_property)
    )


# =============================================================================
# AUTH
# =============================================================================

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            flash('Debes iniciar sesion', 'warning')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '').strip()
        db = get_db()

        pw_hash = hashlib.sha256(password.encode()).hexdigest()
        user = db.execute("SELECT * FROM users WHERE username = ? AND password = ?",
                          (username, pw_hash)).fetchone()

        if user:
            session['user_id'] = user['id']
            session['username'] = user['username']
            session['role'] = user['role']
            log_transaction(db, 'LOGIN', 'users', f'User {username} logged in', 'COMMIT', 'Consistency')
            db.commit()
            flash(f'Bienvenido, {username}!', 'success')
            return redirect(url_for('dashboard'))
        else:
            log_transaction(db, 'LOGIN', 'users', f'Failed login attempt: {username}', 'ROLLBACK', 'Consistency')
            db.commit()
            flash('Credenciales invalidas', 'danger')

    return render_template('login.html')


@app.route('/logout')
def logout():
    db = get_db()
    username = session.get('username', 'unknown')
    log_transaction(db, 'LOGOUT', 'users', f'User {username} logged out', 'COMMIT', 'Durability')
    db.commit()
    session.clear()
    flash('Sesion cerrada', 'info')
    return redirect(url_for('login'))


# =============================================================================
# DASHBOARD
# =============================================================================

@app.route('/')
@login_required
def dashboard():
    db = get_db()
    stats = {
        'students': db.execute("SELECT COUNT(*) FROM students WHERE status='active'").fetchone()[0],
        'products': db.execute("SELECT COUNT(*) FROM products WHERE status='available'").fetchone()[0],
        'invoices': db.execute("SELECT COUNT(*) FROM invoices").fetchone()[0],
        'transactions': db.execute("SELECT COUNT(*) FROM transactions").fetchone()[0],
    }
    recent = db.execute("SELECT * FROM transactions ORDER BY id DESC LIMIT 5").fetchall()
    return render_template('dashboard.html', stats=stats, recent=recent)


# =============================================================================
# STUDENTS CRUD
# =============================================================================

@app.route('/students')
@login_required
def students_list():
    db = get_db()
    students = db.execute("SELECT * FROM students ORDER BY id DESC").fetchall()
    return render_template('students.html', students=students)


@app.route('/students/create', methods=['POST'])
@login_required
def students_create():
    db = get_db()
    code = request.form['code'].strip()
    name = request.form['name'].strip()
    program = request.form['program'].strip()
    semester = int(request.form['semester'])

    try:
        db.execute("INSERT INTO students (code, name, program, semester) VALUES (?, ?, ?, ?)",
                   (code, name, program, semester))
        log_transaction(db, 'INSERT', 'students', f'Student {name} ({code}) created', 'COMMIT', 'Atomicity + Durability')
        db.commit()
        flash(f'Estudiante {name} creado exitosamente', 'success')
    except sqlite3.IntegrityError as e:
        db.rollback()
        log_transaction(db, 'INSERT', 'students', f'Failed to create student {code}: {e}', 'ROLLBACK', 'Atomicity')
        db.commit()
        flash(f'Error: {e}', 'danger')

    return redirect(url_for('students_list'))


@app.route('/students/edit/<int:student_id>', methods=['POST'])
@login_required
def students_edit(student_id):
    db = get_db()
    name = request.form['name'].strip()
    program = request.form['program'].strip()
    semester = int(request.form['semester'])

    try:
        db.execute("UPDATE students SET name=?, program=?, semester=? WHERE id=?",
                   (name, program, semester, student_id))
        log_transaction(db, 'UPDATE', 'students', f'Student ID {student_id} updated', 'COMMIT', 'Atomicity + Consistency')
        db.commit()
        flash('Estudiante actualizado', 'success')
    except sqlite3.IntegrityError as e:
        db.rollback()
        log_transaction(db, 'UPDATE', 'students', f'Failed to update student ID {student_id}: {e}', 'ROLLBACK', 'Atomicity')
        db.commit()
        flash(f'Error: {e}', 'danger')

    return redirect(url_for('students_list'))


@app.route('/students/delete/<int:student_id>', methods=['POST'])
@login_required
def students_delete(student_id):
    db = get_db()
    try:
        db.execute("UPDATE students SET status='inactive' WHERE id=?", (student_id,))
        log_transaction(db, 'DELETE', 'students', f'Student ID {student_id} deactivated', 'COMMIT', 'Atomicity')
        db.commit()
        flash('Estudiante desactivado', 'warning')
    except Exception as e:
        db.rollback()
        flash(f'Error: {e}', 'danger')

    return redirect(url_for('students_list'))


# =============================================================================
# PRODUCTS CRUD
# =============================================================================

@app.route('/products')
@login_required
def products_list():
    db = get_db()
    products = db.execute("SELECT * FROM products ORDER BY id DESC").fetchall()
    return render_template('products.html', products=products)


@app.route('/products/create', methods=['POST'])
@login_required
def products_create():
    db = get_db()
    code = request.form['code'].strip()
    name = request.form['name'].strip()
    price = float(request.form['price'])
    stock = int(request.form['stock'])

    try:
        db.execute("INSERT INTO products (code, name, price, stock) VALUES (?, ?, ?, ?)",
                   (code, name, price, stock))
        log_transaction(db, 'INSERT', 'products', f'Product {name} ({code}) created, stock: {stock}', 'COMMIT', 'Atomicity + Durability')
        db.commit()
        flash(f'Producto {name} creado exitosamente', 'success')
    except sqlite3.IntegrityError as e:
        db.rollback()
        log_transaction(db, 'INSERT', 'products', f'Failed to create product {code}: {e}', 'ROLLBACK', 'Atomicity')
        db.commit()
        flash(f'Error: {e}', 'danger')

    return redirect(url_for('products_list'))


@app.route('/products/edit/<int:product_id>', methods=['POST'])
@login_required
def products_edit(product_id):
    db = get_db()
    name = request.form['name'].strip()
    price = float(request.form['price'])
    stock = int(request.form['stock'])

    try:
        db.execute("UPDATE products SET name=?, price=?, stock=? WHERE id=?",
                   (name, price, stock, product_id))
        log_transaction(db, 'UPDATE', 'products', f'Product ID {product_id} updated', 'COMMIT', 'Consistency')
        db.commit()
        flash('Producto actualizado', 'success')
    except (sqlite3.IntegrityError, sqlite3.OperationalError) as e:
        db.rollback()
        log_transaction(db, 'UPDATE', 'products', f'Failed to update product ID {product_id}: {e}', 'ROLLBACK', 'Consistency')
        db.commit()
        flash(f'Error: {e}', 'danger')

    return redirect(url_for('products_list'))


@app.route('/products/delete/<int:product_id>', methods=['POST'])
@login_required
def products_delete(product_id):
    db = get_db()
    try:
        db.execute("UPDATE products SET status='unavailable' WHERE id=?", (product_id,))
        log_transaction(db, 'DELETE', 'products', f'Product ID {product_id} marked unavailable', 'COMMIT', 'Atomicity')
        db.commit()
        flash('Producto marcado como no disponible', 'warning')
    except Exception as e:
        db.rollback()
        flash(f'Error: {e}', 'danger')

    return redirect(url_for('products_list'))


# =============================================================================
# INVOICING (ACID TRANSACTION DEMO)
# =============================================================================

@app.route('/invoices')
@login_required
def invoices_list():
    db = get_db()
    invoices = db.execute("""
        SELECT i.*, s.name as student_name, p.name as product_name
        FROM invoices i
        JOIN students s ON i.student_id = s.id
        JOIN products p ON i.product_id = p.id
        ORDER BY i.id DESC
    """).fetchall()
    students = db.execute("SELECT * FROM students WHERE status='active'").fetchall()
    products = db.execute("SELECT * FROM products WHERE status='available' AND stock > 0").fetchall()
    return render_template('invoices.html', invoices=invoices, students=students, products=products)


@app.route('/invoices/create', methods=['POST'])
@login_required
def invoices_create():
    """
    ACID TRANSACTION DEMONSTRATION:
    - BEGIN: Start transaction
    - CHECK: Validate stock (Consistency)
    - UPDATE: Deduct stock (part of atomic unit)
    - INSERT: Create invoice (part of atomic unit)
    - COMMIT: Both succeed, or ROLLBACK: neither happens
    """
    db = get_db()
    student_id = int(request.form['student_id'])
    product_id = int(request.form['product_id'])
    quantity = int(request.form['quantity'])

    try:
        # Log BEGIN
        log_transaction(db, 'BEGIN', 'invoices', f'Starting invoice transaction (product:{product_id}, qty:{quantity})', 'BEGIN', 'Atomicity')

        # Check stock (Consistency + Isolation)
        product = db.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()

        if not product:
            raise Exception("Producto no encontrado")

        if product['stock'] < quantity:
            raise Exception(f"Stock insuficiente: disponible {product['stock']}, solicitado {quantity}")

        # Deduct stock
        new_stock = product['stock'] - quantity
        db.execute("UPDATE products SET stock = ? WHERE id = ?", (new_stock, product_id))

        # Generate invoice number
        count = db.execute("SELECT COUNT(*) FROM invoices").fetchone()[0]
        invoice_number = f"FAC-2026-{count + 1:04d}"

        # Calculate total
        total = product['price'] * quantity

        # Insert invoice
        db.execute(
            "INSERT INTO invoices (invoice_number, student_id, product_id, quantity, total) VALUES (?, ?, ?, ?, ?)",
            (invoice_number, student_id, product_id, quantity, total)
        )

        # Log COMMIT
        log_transaction(db, 'INSERT', 'invoices',
                        f'Invoice {invoice_number} created: {quantity}x {product["name"]} = ${total:,.0f}. Stock: {product["stock"]} -> {new_stock}',
                        'COMMIT', 'Atomicity + Consistency')

        # COMMIT - both operations succeed together
        db.commit()
        flash(f'Factura {invoice_number} generada exitosamente. Total: ${total:,.0f} COP', 'success')

    except Exception as e:
        # ROLLBACK - undo everything (stock NOT deducted, invoice NOT created)
        db.rollback()

        log_transaction(db, 'INSERT', 'invoices',
                        f'ROLLBACK: {str(e)}',
                        'ROLLBACK', 'Atomicity')
        db.commit()

        flash(f'Transaccion fallida (ROLLBACK): {e}', 'danger')

    return redirect(url_for('invoices_list'))


@app.route('/invoices/cancel/<int:invoice_id>', methods=['POST'])
@login_required
def invoices_cancel(invoice_id):
    """Compensating transaction: cancel invoice and restore stock"""
    db = get_db()

    try:
        log_transaction(db, 'BEGIN', 'invoices', f'Starting cancellation of invoice ID {invoice_id}', 'BEGIN', 'Atomicity')

        invoice = db.execute("SELECT * FROM invoices WHERE id = ? AND status = 'paid'", (invoice_id,)).fetchone()
        if not invoice:
            raise Exception("Factura no encontrada o ya cancelada")

        # Restore stock (compensating action)
        db.execute("UPDATE products SET stock = stock + ? WHERE id = ?",
                   (invoice['quantity'], invoice['product_id']))

        # Mark invoice as cancelled
        db.execute("UPDATE invoices SET status = 'cancelled' WHERE id = ?", (invoice_id,))

        log_transaction(db, 'UPDATE', 'invoices',
                        f'Invoice {invoice["invoice_number"]} cancelled. Stock restored (+{invoice["quantity"]})',
                        'COMMIT', 'Atomicity (Compensating Transaction)')
        db.commit()
        flash(f'Factura {invoice["invoice_number"]} cancelada. Stock restaurado.', 'warning')

    except Exception as e:
        db.rollback()
        log_transaction(db, 'UPDATE', 'invoices', f'Cancel failed: {e}', 'ROLLBACK', 'Atomicity')
        db.commit()
        flash(f'Error al cancelar: {e}', 'danger')

    return redirect(url_for('invoices_list'))


# =============================================================================
# TRANSACTION LOG
# =============================================================================

@app.route('/transactions')
@login_required
def transactions_list():
    db = get_db()
    txns = db.execute("SELECT * FROM transactions ORDER BY id DESC").fetchall()
    stats = {
        'total': len(txns),
        'commits': sum(1 for t in txns if t['status'] == 'COMMIT'),
        'rollbacks': sum(1 for t in txns if t['status'] == 'ROLLBACK'),
    }
    return render_template('transactions.html', transactions=txns, stats=stats)


# =============================================================================
# ROLLBACK SIMULATION
# =============================================================================

@app.route('/simulate-rollback', methods=['POST'])
@login_required
def simulate_rollback():
    """
    ATOMICITY DEMONSTRATION:
    1. BEGIN transaction
    2. INSERT a dummy student
    3. Force an error (duplicate code)
    4. ROLLBACK - student is NOT saved
    5. Verify: student doesn't exist
    """
    db = get_db()

    log_transaction(db, 'BEGIN', 'students', 'SIMULATION: Starting deliberate rollback demo', 'BEGIN', 'Atomicity')
    db.commit()

    try:
        # Insert dummy student
        db.execute("INSERT INTO students (code, name, program, semester) VALUES (?, ?, ?, ?)",
                   ("TEMP-999", "Estudiante Temporal (ROLLBACK TEST)", "Test Program", 1))

        # Force error: try to insert duplicate
        db.execute("INSERT INTO students (code, name, program, semester) VALUES (?, ?, ?, ?)",
                   ("TEMP-999", "Duplicate!", "Test", 1))

        # This line should never execute
        db.commit()

    except sqlite3.IntegrityError:
        # ROLLBACK: undo the first INSERT too
        db.rollback()

        # Verify student was NOT saved
        check = db.execute("SELECT COUNT(*) FROM students WHERE code = 'TEMP-999'").fetchone()[0]

        log_transaction(db, 'SIMULATION', 'students',
                        f'ROLLBACK executed. Duplicate code violation. Student TEMP-999 exists: {check > 0}. Atomicity verified: data was NOT saved.',
                        'ROLLBACK', 'Atomicity')
        db.commit()

        flash(f'Simulacion ROLLBACK exitosa! El estudiante temporal NO fue guardado (verificado: {check} registros). Atomicidad demostrada.', 'info')

    return redirect(url_for('transactions_list'))


# =============================================================================
# API (for AJAX stock check)
# =============================================================================

@app.route('/api/product/<int:product_id>')
@login_required
def api_product(product_id):
    db = get_db()
    product = db.execute("SELECT id, name, price, stock FROM products WHERE id = ?", (product_id,)).fetchone()
    if product:
        return jsonify(dict(product))
    return jsonify({"error": "not found"}), 404


# =============================================================================
# MAIN
# =============================================================================

if __name__ == '__main__':
    init_db()
    print("=" * 50)
    print("ERP Universidad - Sistemas Transaccionales")
    print("http://localhost:5000")
    print("Usuario: admin | Password: admin123")
    print("=" * 50)
    app.run(debug=True, port=5000)
