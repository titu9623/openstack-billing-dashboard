"""
OpenStack Billing Dashboard — Flask Backend
Integrates with OpenStack APIs via keystoneauth1 + openstack SDK
"""

import os
import time
import json
import logging
from datetime import datetime, timezone
from functools import lru_cache
from flask import Flask, jsonify, request, render_template, abort

# ── OpenStack SDK (optional — gracefully mocked if not configured) ──────────
try:
    import openstack
    OPENSTACK_AVAILABLE = True
except ImportError:
    OPENSTACK_AVAILABLE = False

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

app = Flask(__name__)

# ── Pricing config (USD) ─────────────────────────────────────────────────────
PRICING = {
    "vcpu_per_hr":        0.03,
    "ram_gb_per_hr":      0.005,
    "ssd_gb_per_mo":      0.12,
    "hdd_gb_per_mo":      0.05,
    "object_gb_per_mo":   0.025,
    "floating_ip_per_mo": 3.00,
    "snapshot_gb_per_mo": 0.05,
    "gpu_per_hr":         2.10,
    "lbaas_per_mo":       18.00,
    "bandwidth_gb":       0.08,
}

HOURS_IN_MONTH = 730  # average

# ── In-memory cache ───────────────────────────────────────────────────────────
_cache = {}
CACHE_TTL = 300  # 5 minutes


def cache_get(key):
    entry = _cache.get(key)
    if entry and (time.time() - entry["ts"]) < CACHE_TTL:
        return entry["data"]
    return None


def cache_set(key, data):
    _cache[key] = {"data": data, "ts": time.time()}


def cache_clear():
    _cache.clear()


# ── OpenStack connector ───────────────────────────────────────────────────────
def get_openstack_conn():
    """
    Returns an openstack.connect() connection using environment variables:
      OS_AUTH_URL, OS_USERNAME, OS_PASSWORD, OS_PROJECT_NAME,
      OS_USER_DOMAIN_NAME, OS_PROJECT_DOMAIN_NAME, OS_REGION_NAME
    Or reads clouds.yaml / clouds.yml automatically.
    """
    if not OPENSTACK_AVAILABLE:
        return None
    try:
        conn = openstack.connect(
            auth_url=os.environ.get("OS_AUTH_URL"),
            project_name=os.environ.get("OS_PROJECT_NAME", "admin"),
            username=os.environ.get("OS_USERNAME", "admin"),
            password=os.environ.get("OS_PASSWORD", ""),
            user_domain_name=os.environ.get("OS_USER_DOMAIN_NAME", "Default"),
            project_domain_name=os.environ.get("OS_PROJECT_DOMAIN_NAME", "Default"),
            region_name=os.environ.get("OS_REGION_NAME", "RegionOne"),
        )
        return conn
    except Exception as e:
        log.warning(f"OpenStack connection failed: {e}")
        return None


# ── Live data fetcher ─────────────────────────────────────────────────────────
def fetch_live_billing():
    conn = get_openstack_conn()
    if conn is None:
        log.info("No OpenStack connection — returning demo data")
        return build_demo_data()

    try:
        projects = list(conn.identity.projects())
        result = []

        for proj in projects:
            pid = proj.id
            pname = proj.name

            # Servers
            servers = list(conn.compute.servers(project_id=pid, all_projects=True))
            instance_data = []
            compute_cost = 0.0

            for s in servers:
                flavor_name = s.flavor.get("original_name", "unknown") if s.flavor else "unknown"
                # Estimate vCPU + RAM from flavor if available
                vcpu = s.flavor.get("vcpus", 2) if s.flavor else 2
                ram_gb = (s.flavor.get("ram", 4096) if s.flavor else 4096) / 1024
                gpu = 1 if "gpu" in flavor_name.lower() else 0
                hr_cost = vcpu * PRICING["vcpu_per_hr"] + ram_gb * PRICING["ram_gb_per_hr"] + gpu * PRICING["gpu_per_hr"]
                mo_cost = hr_cost * HOURS_IN_MONTH if s.status == "ACTIVE" else 0

                instance_data.append({
                    "id": s.id,
                    "name": s.name,
                    "status": s.status,
                    "flavor": flavor_name,
                    "vcpu": vcpu,
                    "ram_gb": round(ram_gb, 1),
                    "cost_hr": round(hr_cost, 4),
                    "cost_mo": round(mo_cost, 2),
                })
                compute_cost += mo_cost

            # Volumes
            volumes = list(conn.block_storage.volumes(project_id=pid, all_projects=True))
            volume_data = []
            storage_cost = 0.0

            for v in volumes:
                size_gb = v.size or 0
                vtype = "SSD" if "ssd" in (v.volume_type or "").lower() else "HDD"
                price = PRICING["ssd_gb_per_mo"] if vtype == "SSD" else PRICING["hdd_gb_per_mo"]
                mo_cost = size_gb * price
                volume_data.append({
                    "id": v.id,
                    "name": v.name or v.id[:8],
                    "size_gb": size_gb,
                    "type": vtype,
                    "status": v.status,
                    "cost_mo": round(mo_cost, 2),
                })
                storage_cost += mo_cost

            # Floating IPs
            try:
                fips = list(conn.network.ips(project_id=pid))
            except Exception:
                fips = []
            fip_cost = len(fips) * PRICING["floating_ip_per_mo"]

            # Snapshots
            try:
                snaps = list(conn.block_storage.snapshots(project_id=pid, all_projects=True))
                snap_cost = sum((s.size or 0) * PRICING["snapshot_gb_per_mo"] for s in snaps)
            except Exception:
                snap_cost = 0.0

            total = compute_cost + storage_cost + fip_cost + snap_cost

            result.append({
                "id": pid,
                "name": pname,
                "instances": instance_data,
                "volumes": volume_data,
                "floating_ips": len(fips),
                "costs": {
                    "compute": round(compute_cost, 2),
                    "storage": round(storage_cost, 2),
                    "network": round(fip_cost, 2),
                    "snapshots": round(snap_cost, 2),
                    "total": round(total, 2),
                },
                "resource_counts": {
                    "instances": len(servers),
                    "active_instances": sum(1 for s in servers if s.status == "ACTIVE"),
                    "vcpu": sum(s.flavor.get("vcpus", 0) for s in servers if s.flavor),
                    "ram_gb": sum((s.flavor.get("ram", 0) for s in servers if s.flavor), 0) // 1024,
                    "volumes": len(volumes),
                    "volume_gb": sum(v.size or 0 for v in volumes),
                },
            })

        grand_total = sum(p["costs"]["total"] for p in result)
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "source": "live",
            "grand_total": round(grand_total, 2),
            "projects": result,
            "pricing": PRICING,
        }

    except Exception as e:
        log.error(f"Live fetch failed: {e}")
        return build_demo_data()


# ── Demo data (fallback when no OpenStack) ────────────────────────────────────
def build_demo_data():
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "demo",
        "grand_total": 4150.00,
        "projects": [
            {
                "id": "proj-alpha-001",
                "name": "Alpha team",
                "instances": [
                    {"id":"i-001","name":"web-prod-01","status":"ACTIVE","flavor":"m1.large","vcpu":4,"ram_gb":8,"cost_hr":0.16,"cost_mo":116.80},
                    {"id":"i-002","name":"api-prod-02","status":"ACTIVE","flavor":"m1.xlarge","vcpu":8,"ram_gb":16,"cost_hr":0.32,"cost_mo":233.60},
                    {"id":"i-003","name":"db-primary","status":"ACTIVE","flavor":"m1.2xlarge","vcpu":16,"ram_gb":32,"cost_hr":0.64,"cost_mo":467.20},
                    {"id":"i-004","name":"test-node","status":"ACTIVE","flavor":"m1.small","vcpu":1,"ram_gb":2,"cost_hr":0.04,"cost_mo":29.20},
                ],
                "volumes": [
                    {"id":"v-001","name":"db-data-vol","size_gb":500,"type":"SSD","status":"in-use","cost_mo":60.00},
                ],
                "floating_ips": 2,
                "costs": {"compute": 846.80, "storage": 60.00, "network": 6.00, "snapshots": 12.50, "total": 925.30},
                "resource_counts": {"instances": 4, "active_instances": 4, "vcpu": 29, "ram_gb": 58, "volumes": 1, "volume_gb": 500},
            },
            {
                "id": "proj-beta-002",
                "name": "Beta analytics",
                "instances": [
                    {"id":"i-005","name":"analytics-01","status":"ACTIVE","flavor":"m1.large","vcpu":4,"ram_gb":8,"cost_hr":0.16,"cost_mo":116.80},
                    {"id":"i-006","name":"spark-worker","status":"ACTIVE","flavor":"c1.4xlarge","vcpu":16,"ram_gb":32,"cost_hr":0.64,"cost_mo":467.20},
                    {"id":"i-007","name":"staging-app","status":"SHUTOFF","flavor":"m1.medium","vcpu":2,"ram_gb":4,"cost_hr":0.00,"cost_mo":0.00},
                ],
                "volumes": [
                    {"id":"v-002","name":"media-store","size_gb":2048,"type":"HDD","status":"in-use","cost_mo":102.40},
                    {"id":"v-003","name":"log-archive","size_gb":1024,"type":"HDD","status":"in-use","cost_mo":51.20},
                ],
                "floating_ips": 2,
                "costs": {"compute": 584.00, "storage": 153.60, "network": 6.00, "snapshots": 5.00, "total": 748.60},
                "resource_counts": {"instances": 3, "active_instances": 2, "vcpu": 22, "ram_gb": 44, "volumes": 2, "volume_gb": 3072},
            },
            {
                "id": "proj-gamma-003",
                "name": "Gamma ML",
                "instances": [
                    {"id":"i-008","name":"ml-trainer-01","status":"ACTIVE","flavor":"g1.gpu4","vcpu":16,"ram_gb":64,"cost_hr":2.42,"cost_mo":1766.60},
                    {"id":"i-009","name":"ml-trainer-02","status":"ACTIVE","flavor":"g1.gpu4","vcpu":16,"ram_gb":64,"cost_hr":2.42,"cost_mo":1766.60},
                ],
                "volumes": [
                    {"id":"v-004","name":"model-weights","size_gb":800,"type":"SSD","status":"in-use","cost_mo":96.00},
                ],
                "floating_ips": 2,
                "costs": {"compute": 3533.20, "storage": 96.00, "network": 6.00, "snapshots": 8.00, "total": 3643.20},
                "resource_counts": {"instances": 2, "active_instances": 2, "vcpu": 32, "ram_gb": 128, "volumes": 1, "volume_gb": 800},
            },
        ],
        "pricing": PRICING,
    }


# ─────────────────────────────────────────────────────────────────────────────
# API Routes
# ─────────────────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("dashboard.html")


@app.route("/api/health")
def health():
    conn = get_openstack_conn()
    return jsonify({
        "status": "ok",
        "openstack_connected": conn is not None,
        "openstack_sdk_available": OPENSTACK_AVAILABLE,
        "cache_entries": len(_cache),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    })


@app.route("/api/billing")
def billing():
    refresh = request.args.get("refresh", "").lower() == "true"
    if refresh:
        cache_clear()

    cached = cache_get("billing")
    if cached:
        cached["from_cache"] = True
        return jsonify(cached)

    data = fetch_live_billing()
    cache_set("billing", data)
    data["from_cache"] = False
    return jsonify(data)


@app.route("/api/project/<project_id>")
def project_detail(project_id):
    cached = cache_get("billing")
    billing_data = cached if cached else fetch_live_billing()

    project = next((p for p in billing_data["projects"] if p["id"] == project_id), None)
    if project is None:
        abort(404, description=f"Project '{project_id}' not found")
    return jsonify(project)


@app.route("/api/pricing")
def pricing():
    return jsonify({"pricing": PRICING, "hours_in_month": HOURS_IN_MONTH})


@app.route("/api/refresh", methods=["POST"])
def refresh():
    cache_clear()
    return jsonify({"status": "cache_cleared", "timestamp": datetime.now(timezone.utc).isoformat()})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    debug = os.environ.get("FLASK_DEBUG", "0") == "1"
    log.info(f"Starting OpenStack Billing Dashboard on port {port}")
    app.run(host="0.0.0.0", port=port, debug=debug)
