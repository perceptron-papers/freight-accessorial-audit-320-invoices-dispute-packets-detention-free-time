"""Run one business build in a Floo sandbox: create (keep-warm 0), copy the
script in, phase 1, idle wait for a simulated human approval, list the
persisted queue, copy approvals in, phase 2, terminate.

Usage: run_build.py APP SCRIPT DECISION_JSON OUT_JSON IDLE_SECONDS
Requires floo CLI, active org floo-org. Zero model calls.
"""
import json, os, subprocess, sys, time

FLOO = os.path.expanduser("~/.local/bin/floo")

def run(args, timeout=240):
    t0 = time.perf_counter()
    p = subprocess.run([FLOO, "--json"] + args, capture_output=True, text=True, timeout=timeout)
    return round(time.perf_counter() - t0, 3), p

def main():
    app, script, decision, out_path = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
    idle = float(sys.argv[5]) if len(sys.argv) > 5 else 30
    _, p = run(["orgs", "list"])
    orgs = json.loads(p.stdout)["data"]["orgs"]
    cur = [o for o in orgs if o["current"]][0]
    assert cur["slug"] == "floo-org", cur["slug"]
    result = {"org": "floo-org", "app": app, "script": os.path.basename(script)}
    dt, p = run(["sandboxes", "create", "--app", app, "--size", "small",
                 "--timeout", "900", "--keep-warm", "0", "--tag", "task=biz-1218"])
    data = json.loads(p.stdout)
    assert data.get("success"), data
    sb = data["data"].get("id") or data["data"].get("sandbox_id")
    result["sandbox"] = sb
    result["create_wall_s"] = dt
    print("sandbox", sb, "create", dt, flush=True)
    try:
        dt, p = run(["sandboxes", "cp", script, f"{sb}:/work/{os.path.basename(script)}"])
        result["cp_in_wall_s"] = dt; result["cp_in_rc"] = p.returncode
        dt, p = run(["sandboxes", "exec", sb, "--", "python3", f"/work/{os.path.basename(script)}", "phase1"])
        result["phase1_wall_s"] = dt; result["phase1_rc"] = p.returncode
        result["phase1_stdout"] = p.stdout.strip()[-2000:]; result["phase1_stderr"] = p.stderr.strip()[-500:]
        print("phase1", dt, p.stdout.strip()[-300:], flush=True)
        # Simulated human approval wait: no commands run, keep-warm is 0.
        t0 = time.time(); time.sleep(idle); result["idle_wait_s"] = round(time.time() - t0, 1)
        dt, p = run(["sandboxes", "ls", sb, "/work"])
        result["ls_after_idle_wall_s"] = dt; result["ls_after_idle_rc"] = p.returncode
        result["ls_after_idle"] = (p.stdout + p.stderr).strip()[-2000:]
        print("ls after idle", dt, result["ls_after_idle"][-300:], flush=True)
        approvals = os.path.join(os.path.dirname(out_path), "approvals.json")
        json.dump({"decision": decision, "approver": "simulated"}, open(approvals, "w"))
        dt, p = run(["sandboxes", "cp", approvals, f"{sb}:/work/approvals.json"])
        result["cp_approval_wall_s"] = dt; result["cp_approval_rc"] = p.returncode
        dt, p = run(["sandboxes", "exec", sb, "--", "python3", f"/work/{os.path.basename(script)}", "phase2"])
        result["phase2_wall_s"] = dt; result["phase2_rc"] = p.returncode
        result["phase2_stdout"] = p.stdout.strip()[-2000:]; result["phase2_stderr"] = p.stderr.strip()[-500:]
        print("phase2", dt, p.stdout.strip()[-300:], flush=True)
    finally:
        dt, p = run(["sandboxes", "terminate", "--yes-i-know-this-destroys-data", sb])
        result["terminate_wall_s"] = dt; result["terminate_rc"] = p.returncode
        print("terminated", dt, p.returncode, flush=True)
    json.dump(result, open(out_path, "w"), indent=2)
    print(json.dumps(result, indent=2))

if __name__ == "__main__":
    main()
