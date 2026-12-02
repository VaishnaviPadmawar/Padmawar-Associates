# Padmawar Associates website

The site is served by a small Python backend. Website enquiries are saved in a
local SQLite database and can be reviewed in the password-protected dashboard.
No third-party Python packages are required.

## Run locally on Windows

Use Python 3.10 or newer. In PowerShell, open this project folder and run:

```powershell
$env:ADMIN_PASSWORD = "choose-your-admin-password"
$env:PORT = "8765"
py server.py
```

Replace `choose-your-admin-password` with your chosen password before running
the command. Do not save the password in this README or commit it to the
project. Open [http://127.0.0.1:8765](http://127.0.0.1:8765) for the website and
[http://127.0.0.1:8765/admin](http://127.0.0.1:8765/admin) for the enquiry
dashboard. Keep the PowerShell window open while using the site; press
`Ctrl+C` to stop the server.

The dashboard lets you review enquiries, mark them new/contacted/closed, and
download a CSV export. Enquiry data is stored in `data/enquiries.sqlite3`.
Back up that file securely and limit access to the computer/account that runs
the site.

## Hosting

The included server is intended for local development and small private
deployments; Python's built-in HTTP server is not a hardened public production
server. To publish the site, deploy the Python application behind a hosting
platform or production web server that provides HTTPS, process supervision,
and persistent disk storage. Set a strong `ADMIN_PASSWORD` in the host's
secret/environment settings and enable secure admin cookies with
`COOKIE_SECURE=1` when served over HTTPS. Keep the SQLite database on
persistent storage and include it in encrypted backups. When deployed behind
a trusted reverse proxy, configure it to overwrite `X-Forwarded-For` and set
`TRUST_PROXY=1` so submission limits use visitor IPs; leave this disabled for
direct connections. Do not commit database files or passwords.

## Tests

Run the backend integration tests with:

```powershell
py -m unittest discover -s tests -v
```

## GitHub Pages

The public static site is deployed at
<https://vaishnavipadmawar.github.io/Padmawar-Associates/>.
GitHub Pages does not run the Python backend, admin dashboard, or SQLite
database. On Pages, the contact form opens WhatsApp with the enquiry details
for the visitor to review and send. The full backend remains available when
the application is run on a Python host.
