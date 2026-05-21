
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, unquote_plus
from pathlib import Path
from http.cookies import SimpleCookie
from email.parser import BytesParser
from email.policy import default
from hashlib import pbkdf2_hmac
from hmac import compare_digest
import json
import mysql.connector
import os
import random
import secrets
import time

BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / 'uploads'

DB_CONFIG = {
    'host': os.environ.get('RAMAN_DB_HOST', 'localhost'),
    'port': int(os.environ.get('RAMAN_DB_PORT', '3306')),
    'user': os.environ.get('RAMAN_DB_USER', 'root'),
    'password': os.environ.get('RAMAN_DB_PASSWORD', ''),
    'database': os.environ.get('RAMAN_DB_NAME', 'raman_db'),
}

SESSION_TTL = 60 * 60 * 8
sessions = {}


def password_hash(password):
    salt = secrets.token_bytes(16)
    digest = pbkdf2_hmac('sha256', password.encode('utf-8'), salt, 120000)
    return 'pbkdf2_sha256$120000$' + salt.hex() + '$' + digest.hex()


def password_verify(password, stored):
    try:
        algo, iterations, salt_hex, digest_hex = stored.split('$')
        if algo != 'pbkdf2_sha256':
            return False
        digest = pbkdf2_hmac('sha256', password.encode('utf-8'), bytes.fromhex(salt_hex), int(iterations)).hex()
        return compare_digest(digest, digest_hex)
    except Exception:
        return False


def connect(include_database=True):
    cfg = DB_CONFIG.copy()
    if not include_database:
        cfg.pop('database', None)
    return mysql.connector.connect(**cfg)


def query_all(sql, params=None):
    conn = connect()
    cur = conn.cursor(dictionary=True)
    cur.execute(sql, params or ())
    result = cur.fetchall()
    cur.close()
    conn.close()
    return result


def query_one(sql, params=None):
    rows = query_all(sql, params)
    return rows[0] if rows else None


def execute(sql, params=None):
    conn = connect()
    cur = conn.cursor()
    cur.execute(sql, params or ())
    conn.commit()
    cur.close()
    conn.close()


def init_db():
    UPLOAD_DIR.mkdir(exist_ok=True)
    server_conn = connect(include_database=False)
    cur = server_conn.cursor()
    safe_db = DB_CONFIG['database'].replace('`', '')
    cur.execute(f'CREATE DATABASE IF NOT EXISTS `{safe_db}`')
    cur.close()
    server_conn.close()

    conn = connect()
    cur = conn.cursor()
    statements = [
        "CREATE TABLE IF NOT EXISTS users (id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY, name VARCHAR(50) NOT NULL, email VARCHAR(50) NOT NULL UNIQUE, password VARCHAR(255) NOT NULL, role ENUM('admin', 'doctor', 'patient') NOT NULL, doctor_id INT UNSIGNED NULL, mobile VARCHAR(20) NULL, address TEXT NULL, reg_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP, CONSTRAINT fk_users_doctor FOREIGN KEY (doctor_id) REFERENCES users(id) ON DELETE SET NULL)",
        "CREATE TABLE IF NOT EXISTS readings (id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY, user_id INT UNSIGNED NOT NULL, glucose_level FLOAT NOT NULL, timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP, FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE)",
        "CREATE TABLE IF NOT EXISTS messages (id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY, sender_id INT UNSIGNED NOT NULL, receiver_id INT UNSIGNED NOT NULL, content TEXT NOT NULL, attachment VARCHAR(255) NULL, timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP, FOREIGN KEY (sender_id) REFERENCES users(id) ON DELETE CASCADE, FOREIGN KEY (receiver_id) REFERENCES users(id) ON DELETE CASCADE)",
        "CREATE TABLE IF NOT EXISTS alerts (id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY, user_id INT UNSIGNED NOT NULL, type ENUM('High', 'Low') NOT NULL, message VARCHAR(255) NOT NULL, is_read BOOLEAN DEFAULT FALSE, timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP, FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE)",
        "CREATE TABLE IF NOT EXISTS prescriptions (id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY, patient_id INT UNSIGNED NOT NULL, doctor_id INT UNSIGNED NOT NULL, medication VARCHAR(100) NOT NULL, dosage VARCHAR(100) NOT NULL, instructions TEXT, attachment VARCHAR(255) NULL, timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP, FOREIGN KEY (patient_id) REFERENCES users(id) ON DELETE CASCADE, FOREIGN KEY (doctor_id) REFERENCES users(id) ON DELETE CASCADE)",
    ]
    for statement in statements:
        cur.execute(statement)
    cur.execute('SELECT id FROM users WHERE email = %s', ('admin@raman.com',))
    admin = cur.fetchone()
    admin_password = password_hash('admin123')
    if admin:
        cur.execute('UPDATE users SET password = %s, role = %s WHERE email = %s', (admin_password, 'admin', 'admin@raman.com'))
    else:
        cur.execute('INSERT INTO users (name, email, password, role) VALUES (%s, %s, %s, %s)', ('System Admin', 'admin@raman.com', admin_password, 'admin'))
    conn.commit()
    cur.close()
    conn.close()


class Handler(SimpleHTTPRequestHandler):
    server_version = 'RamanPythonMySQL/1.0'

    def translate_path(self, path):
        rel = urlparse(path).path.lstrip('/') or 'index.html'
        return str(BASE_DIR / rel)

    def json_response(self, payload, status=200, cookie=None):
        body = json.dumps(payload, default=str).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        if cookie:
            self.send_header('Set-Cookie', cookie)
        self.end_headers()
        self.wfile.write(body)

    def text_response(self, text, status=200):
        body = text.encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'text/plain; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        length = int(self.headers.get('Content-Length', '0') or '0')
        raw = self.rfile.read(length) if length else b'{}'
        try:
            return json.loads(raw.decode('utf-8'))
        except json.JSONDecodeError:
            return {}

    def read_form(self):
        ctype = self.headers.get('Content-Type', '')
        length = int(self.headers.get('Content-Length', '0') or '0')
        raw = self.rfile.read(length) if length else b''
        if ctype.startswith('application/json'):
            try:
                return json.loads(raw.decode('utf-8')), {}
            except json.JSONDecodeError:
                return {}, {}
        if ctype.startswith('multipart/form-data'):
            message = BytesParser(policy=default).parsebytes(b'Content-Type: ' + ctype.encode() + b'\r\n\r\n' + raw)
            data, files = {}, {}
            for part in message.iter_parts():
                name = part.get_param('name', header='content-disposition')
                filename = part.get_filename()
                payload = part.get_payload(decode=True) or b''
                if filename:
                    files[name] = {'filename': filename, 'content': payload}
                else:
                    data[name] = payload.decode(part.get_content_charset() or 'utf-8', errors='replace')
            return data, files
        data = {}
        for item in raw.decode('utf-8', errors='replace').split('&'):
            if '=' in item:
                key, value = item.split('=', 1)
                data[unquote_plus(key)] = unquote_plus(value)
        return data, {}

    def save_upload(self, file_item):
        if not file_item:
            return None
        UPLOAD_DIR.mkdir(exist_ok=True)
        safe_name = Path(file_item['filename']).name
        target_name = f'{int(time.time())}_{safe_name}'
        target = UPLOAD_DIR / target_name
        target.write_bytes(file_item['content'])
        return 'uploads/' + target_name

    def current_user(self):
        cookie = SimpleCookie(self.headers.get('Cookie', ''))
        sid = cookie.get('raman_session')
        if not sid:
            return None
        session = sessions.get(sid.value)
        if not session or session['expires'] < time.time():
            sessions.pop(sid.value, None)
            return None
        return session['user']

    def require_user(self, role=None):
        user = self.current_user()
        if not user or (role and user.get('role') != role):
            self.json_response({'success': False, 'message': 'Unauthorized'}, 401)
            return None
        return user

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path.startswith('/api/'):
            self.handle_api('GET', parsed)
            return
        super().do_GET()

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path.startswith('/api/'):
            self.handle_api('POST', parsed)
            return
        self.send_error(404)

    def handle_api(self, method, parsed):
        action = (parse_qs(parsed.query).get('action') or [''])[0]
        api = parsed.path.removeprefix('/api/')
        try:
            if api == 'auth':
                return self.auth(method, action)
            if api == 'admin':
                return self.admin(method, action)
            if api == 'doctor':
                return self.doctor(method, action, parse_qs(parsed.query))
            if api == 'patient':
                return self.patient(method, action)
            if api == 'user':
                return self.user_profile(method, action)
            if api == 'generate_data':
                return self.generate_data()
            self.json_response({'success': False, 'message': 'Unknown API'}, 404)
        except mysql.connector.Error as exc:
            self.json_response({'success': False, 'message': 'Database error: ' + str(exc)}, 500)
        except Exception as exc:
            self.json_response({'success': False, 'message': 'Server error: ' + str(exc)}, 500)

    def auth(self, method, action):
        data = self.read_json() if method == 'POST' else {}
        if method == 'POST' and action == 'register':
            execute('INSERT INTO users (name, email, password, role, doctor_id) VALUES (%s, %s, %s, %s, %s)', (data.get('name'), data.get('email'), password_hash(data.get('password', '')), data.get('role'), data.get('doctor_id')))
            self.json_response({'success': True, 'message': 'User registered successfully'})
        elif method == 'POST' and action == 'login':
            user = query_one('SELECT id, name, password, role, doctor_id FROM users WHERE email = %s', (data.get('email'),))
            if not user:
                return self.json_response({'success': False, 'message': 'User not found'})
            if not password_verify(data.get('password', ''), user['password']):
                return self.json_response({'success': False, 'message': 'Invalid password'})
            payload = {'id': user['id'], 'name': user['name'], 'role': user['role'], 'doctor_id': user['doctor_id']}
            sid = secrets.token_hex(32)
            sessions[sid] = {'user': payload, 'expires': time.time() + SESSION_TTL}
            self.json_response({'success': True, 'message': 'Login successful', 'user': payload}, cookie=f'raman_session={sid}; Path=/; HttpOnly; SameSite=Lax')
        elif method == 'POST' and action == 'logout':
            self.json_response({'success': True, 'message': 'Logged out'}, cookie='raman_session=; Path=/; Max-Age=0')
        else:
            self.json_response({'success': False, 'message': 'Invalid action'})

    def admin(self, method, action):
        user = self.require_user('admin')
        if not user:
            return
        if method == 'GET' and action == 'get_users':
            self.json_response({'success': True, 'users': query_all('SELECT id, name, email, role, doctor_id FROM users')})
        elif method == 'GET' and action == 'get_doctors':
            self.json_response({'success': True, 'doctors': query_all("SELECT id, name FROM users WHERE role = 'doctor'")})
        elif method == 'POST' and action == 'delete_user':
            data = self.read_json()
            execute('DELETE FROM users WHERE id = %s', (data.get('id'),))
            self.json_response({'success': True, 'message': 'User deleted'})
        elif method == 'POST' and action == 'assign_doctor':
            data = self.read_json()
            execute("UPDATE users SET doctor_id = %s WHERE id = %s AND role = 'patient'", (data.get('doctor_id'), data.get('patient_id')))
            self.json_response({'success': True, 'message': 'Doctor assigned'})
        else:
            self.json_response({'success': False, 'message': 'Invalid action'})

    def doctor(self, method, action, params):
        user = self.require_user('doctor')
        if not user:
            return
        doctor_id = user['id']
        if method == 'GET' and action == 'get_patients':
            self.json_response({'success': True, 'patients': query_all('SELECT id, name, email FROM users WHERE doctor_id = %s', (doctor_id,))})
        elif method == 'GET' and action == 'get_patient_details':
            patient_id = (params.get('patient_id') or [''])[0]
            readings = query_all('SELECT glucose_level, timestamp FROM readings WHERE user_id = %s ORDER BY timestamp DESC LIMIT 20', (patient_id,))
            alerts = query_all('SELECT * FROM alerts WHERE user_id = %s ORDER BY timestamp DESC LIMIT 5', (patient_id,))
            self.json_response({'success': True, 'readings': readings, 'alerts': alerts})
        elif method == 'GET' and action == 'get_messages':
            patient_id = (params.get('patient_id') or [''])[0]
            messages = query_all("SELECT m.*, u.name as sender_name FROM messages m JOIN users u ON m.sender_id = u.id WHERE (m.sender_id = %s AND m.receiver_id = %s) OR (m.sender_id = %s AND m.receiver_id = %s) ORDER BY m.timestamp ASC", (doctor_id, patient_id, patient_id, doctor_id))
            self.json_response({'success': True, 'messages': messages})
        elif method == 'POST' and action == 'add_prescription':
            data, files = self.read_form()
            attachment = self.save_upload(files.get('attachment'))
            execute('INSERT INTO prescriptions (patient_id, doctor_id, medication, dosage, instructions, attachment) VALUES (%s, %s, %s, %s, %s, %s)', (data.get('patient_id'), doctor_id, data.get('medication'), data.get('dosage'), data.get('instructions'), attachment))
            self.json_response({'success': True, 'message': 'Prescription added'})
        elif method == 'POST' and action == 'add_note':
            data, files = self.read_form()
            attachment = self.save_upload(files.get('attachment'))
            execute('INSERT INTO messages (sender_id, receiver_id, content, attachment) VALUES (%s, %s, %s, %s)', (doctor_id, data.get('patient_id'), 'Doctor Note: ' + data.get('content', ''), attachment))
            self.json_response({'success': True, 'message': 'Note added'})
        else:
            self.json_response({'success': False, 'message': 'Invalid action'})

    def patient(self, method, action):
        user = self.require_user()
        if not user:
            return
        user_id = user['id']
        if method == 'GET' and action == 'get_readings':
            self.json_response({'success': True, 'readings': query_all('SELECT glucose_level, timestamp FROM readings WHERE user_id = %s ORDER BY timestamp DESC LIMIT 50', (user_id,))})
        elif method == 'GET' and action == 'get_messages':
            messages = query_all('SELECT m.*, u.name as sender_name FROM messages m JOIN users u ON m.sender_id = u.id WHERE m.receiver_id = %s OR m.sender_id = %s ORDER BY m.timestamp ASC', (user_id, user_id))
            self.json_response({'success': True, 'messages': messages})
        elif method == 'GET' and action == 'get_prescriptions':
            prescriptions = query_all('SELECT p.*, u.name as doctor_name FROM prescriptions p JOIN users u ON p.doctor_id = u.id WHERE p.patient_id = %s ORDER BY p.timestamp DESC', (user_id,))
            self.json_response({'success': True, 'prescriptions': prescriptions})
        elif method == 'POST' and action == 'send_message':
            data, files = self.read_form()
            attachment = self.save_upload(files.get('attachment'))
            execute('INSERT INTO messages (sender_id, receiver_id, content, attachment) VALUES (%s, %s, %s, %s)', (user_id, data.get('receiver_id'), data.get('content'), attachment))
            self.json_response({'success': True, 'message': 'Message sent'})
        else:
            self.json_response({'success': False, 'message': 'Invalid action'})

    def user_profile(self, method, action):
        user = self.require_user()
        if not user:
            return
        if method == 'GET' and action == 'get_profile':
            self.json_response({'success': True, 'profile': query_one('SELECT name, email, role, mobile, address FROM users WHERE id = %s', (user['id'],))})
        elif method == 'POST' and action == 'update_profile':
            data = self.read_json()
            execute('UPDATE users SET name = %s, mobile = %s, address = %s WHERE id = %s', (data.get('name'), data.get('mobile'), data.get('address'), user['id']))
            user['name'] = data.get('name')
            self.json_response({'success': True, 'message': 'Profile updated successfully'})
        else:
            self.json_response({'success': False, 'message': 'Invalid action'})

    def generate_data(self):
        patients = query_all("SELECT id FROM users WHERE role = 'patient'")
        conn = connect()
        cur = conn.cursor()
        for patient in patients:
            glucose = random.randint(60, 220)
            cur.execute('INSERT INTO readings (user_id, glucose_level) VALUES (%s, %s)', (patient['id'], glucose))
            if glucose > 180:
                cur.execute('INSERT INTO alerts (user_id, type, message) VALUES (%s, %s, %s)', (patient['id'], 'High', f'High glucose level detected: {glucose} mg/dL'))
            elif glucose < 70:
                cur.execute('INSERT INTO alerts (user_id, type, message) VALUES (%s, %s, %s)', (patient['id'], 'Low', f'Low glucose level detected: {glucose} mg/dL'))
        conn.commit()
        cur.close()
        conn.close()
        self.text_response(f'Data generated for {len(patients)} patients.')


if __name__ == '__main__':
    init_db()
    port = int(os.environ.get('RAMAN_PORT', '8000'))
    print(f'Raman Monitoring System running at http://localhost:{port}')
    print('MySQL database:', DB_CONFIG['host'], DB_CONFIG['port'], DB_CONFIG['database'])
    print('Admin login: admin@raman.com / admin123')
    ThreadingHTTPServer(('localhost', port), Handler).serve_forever()
