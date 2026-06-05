# OpenStack Billing Dashboard

A full-stack cloud billing dashboard that connects to any OpenStack deployment
via the official OpenStack SDK. Falls back to rich demo data if no credentials
are configured.

---

## Features

| Feature | Description |
|---|---|
| Live data | Reads real instances, volumes, floating IPs from OpenStack APIs |
| Tenant/project isolation | Filter billing per project |
| Cost calculation | Computes monthly cost from vCPU, RAM, storage, GPU, network |
| Caching | 5-minute in-memory cache, force-bust with `?refresh=true` |
| CSV export | Download billing breakdown |
| Demo fallback | Runs without OpenStack — shows realistic demo data |

---

## API Endpoints

| Endpoint | Method | Description |
|---|---|---|
| `/` | GET | Dashboard UI |
| `/api/health` | GET | Health check + OpenStack connection status |
| `/api/billing` | GET | Full billing payload for all projects |
| `/api/billing?refresh=true` | GET | Force-refresh (bust cache) |
| `/api/project/<id>` | GET | Single project detail |
| `/api/pricing` | GET | Current pricing config |
| `/api/refresh` | POST | Clear in-memory cache |

---

## Quick Start

### 1. Install dependencies

```bash
cd openstack-billing
pip install -r requirements.txt
```

### 2. Configure OpenStack credentials

**Option A — clouds.yaml (recommended)**

Edit `clouds.yaml` with your OpenStack details, then:
```bash
export OS_CLOUD=mycloud
```

You can download clouds.yaml from Horizon → Identity → Application Credentials.

**Option B — environment variables**

```bash
cp .env.example .env
# Edit .env with your OS_AUTH_URL, OS_USERNAME, OS_PASSWORD, etc.
```

**Option C — openrc.sh**

```bash
source /path/to/your-openrc.sh
```

### 3. Run locally

```bash
# Development
FLASK_DEBUG=1 python app.py

# Production (gunicorn)
gunicorn --bind 0.0.0.0:5000 --workers 2 app:app
```

Open http://localhost:5000

---

## Docker

```bash
# Build
docker build -t openstack-billing .

# Run with credentials
docker run -p 5000:5000 \
  -e OS_AUTH_URL=https://your-keystone:5000/v3 \
  -e OS_USERNAME=admin \
  -e OS_PASSWORD=secret \
  -e OS_PROJECT_NAME=admin \
  openstack-billing

# Or mount clouds.yaml
docker run -p 5000:5000 \
  -v ~/.config/openstack:/root/.config/openstack:ro \
  -e OS_CLOUD=mycloud \
  openstack-billing
```

---

## Deploy on the OpenStack VM itself

1. SSH into your OpenStack controller or a VM with network access to Keystone.
2. Clone/copy this project.
3. Install requirements: `pip install -r requirements.txt`
4. Source your openrc: `source /etc/openstack/admin-openrc.sh`
5. Run: `gunicorn --bind 0.0.0.0:5000 app:app`
6. Open the controller IP on port 5000 in your browser.

To run as a systemd service:

```ini
# /etc/systemd/system/os-billing.service
[Unit]
Description=OpenStack Billing Dashboard
After=network.target

[Service]
User=ubuntu
WorkingDirectory=/opt/openstack-billing
EnvironmentFile=/opt/openstack-billing/.env
ExecStart=/usr/local/bin/gunicorn --bind 0.0.0.0:5000 --workers 2 app:app
Restart=always

[Install]
WantedBy=multi-user.target
```

```bash
systemctl enable --now os-billing
```

---

## Pricing customization

Edit the `PRICING` dict in `app.py`:

```python
PRICING = {
    "vcpu_per_hr":        0.03,   # per vCPU per hour
    "ram_gb_per_hr":      0.005,  # per GB RAM per hour
    "ssd_gb_per_mo":      0.12,   # SSD block storage per GB/month
    "hdd_gb_per_mo":      0.05,   # HDD block storage per GB/month
    "object_gb_per_mo":   0.025,  # object storage per GB/month
    "floating_ip_per_mo": 3.00,   # per floating IP per month
    "snapshot_gb_per_mo": 0.05,   # snapshot per GB/month
    "gpu_per_hr":         2.10,   # per GPU per hour
    "lbaas_per_mo":       18.00,  # LBaaS per month
    "bandwidth_gb":       0.08,   # egress per GB
}
```

---

## Requirements

- Python 3.10+
- OpenStack with Keystone v3, Nova, Cinder, Neutron APIs
- Network access from the host running this app to the OpenStack endpoints
