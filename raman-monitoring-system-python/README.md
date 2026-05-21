# Raman Monitoring System - Python + MySQL

This version does not require XAMPP. It uses:

- Python for the web backend
- MySQL Server for the database
- MySQL Workbench as an optional database management tool

## Recommended Setup

Install these:

1. Python 3
2. MySQL Server Community Edition
3. MySQL Workbench
4. Git

MySQL Workbench is suitable for viewing tables, running SQL, exporting data, and managing users. It is not the database server by itself.

## Run Locally

Create a MySQL database/user in MySQL Workbench or let the app create `raman_db` using your MySQL login.

Install dependency:

```powershell
python -m pip install -r requirements.txt
```

Set your local database settings:

```powershell
$env:RAMAN_DB_HOST='127.0.0.1'
$env:RAMAN_DB_PORT='3306'
$env:RAMAN_DB_USER='root'
$env:RAMAN_DB_PASSWORD='your_mysql_password'
$env:RAMAN_DB_NAME='raman_db'
python server.py
```

Open:

http://localhost:8000

Default app login:

- Email: admin@raman.com
- Password: admin123

## GitHub

Push the source code to GitHub. Do not push passwords, `.env` files, or uploaded patient files.

Useful commands:

```powershell
git init
git add .
git commit -m "Convert app to Python MySQL backend"
git branch -M main
git remote add origin https://github.com/YOUR_USERNAME/YOUR_REPOSITORY.git
git push -u origin main
```

## Database Schema

The app creates tables automatically on startup. The same table definitions are also saved in `schema.sql` for MySQL Workbench or manual setup.
