# Automatic updates for the portfolio sandbox

An update waits for the sandbox to finish its current 24-hour visit window. A merge never stops the running generation. A release that becomes ready just after startup can take almost a day to appear. The site is unavailable during replacement, including several minutes for image verification and the local reset rehearsal. Coolify and MAGE keep running.

## How an update reaches the site

1. The [publication workflow](../.github/workflows/publish-portfolio-sandbox.yml) checks the latest CI and release rehearsal push runs for the same current `main` commit. The first completion can arrive while the other job is running. Only a complete pair qualifies. Per-commit concurrency and the named evidence artifact prevent duplicate publication.
2. The existing `portfolio-sandbox-release` environment can still require reviewer approval. The workflow checks the branch again, publishes and scans both registry digests and saves the release record. Manual publication remains available. The host ignores manual publications.
3. On the next service start, normally after scheduled disposal, the [installed selector](../scripts/activate_portfolio_release.py) checks the [release record](../scripts/portfolio_release_source.py) against GitHub and verifies the archive checksum and both successful push runs. It skips selection if the supervisor needs to handle leftover resources or a fail-stop marker.
4. The host requires a descendant of the installed commit and accepts only changes under `backend`, `frontend`, `ml`, `docs` or the root README. Changes to the supervisor, workflows, deployment configuration or other files require a new manual baseline. An intervening commit without matching release checks delays selection until the branch head qualifies.
5. The selector verifies the local rollback IDs and scans the prior registry digests. It pulls the new images by digest, checks their runtime IDs, and runs the three-generation rehearsal on loopback. It rechecks GitHub and resource disposal before switching a single symlink that selects the checkout and both image IDs together. No AWS key or SSH credential goes to GitHub.

## Enable after the first certified release

Use the [manual deployment procedure](portfolio-sandbox-deployment.md) for the initial release containing this automation. Complete its protected host checks, including a rollback drill. Set up the following while staging protection is active and the supervisor is stopped after verified disposal. Do not interrupt a public generation to enable automation.

The host needs system Python 3.11 or later, the locked Python 3.12+ rehearsal interpreter in step 5, Docker with Buildx, Git, Trivy 0.74.0 and enough room for both releases. Verify that `/opt/recipe-lab/tooling/rehearsal-venv` uses the baseline's lockfile. The selector refuses a new checkout with less than 4 GiB free. It assumes anonymous read access to the public repository and packages. Leave private deployments on the manual procedure.

The [release check](../deploy/systemd/recipe-lab-release-check.service) runs once before each automatic start, including restarts after expiry. It has its own 1 GiB memory limit and temporary scan cache. The supervisor keeps its 256 MiB limit. Test capacity alongside MAGE. The checker does not load the proxy configuration or receive its secret. Only the checker needs write access to the automatic release directory.

Create a repository-scoped reader with just Actions and Contents read access. Install its value on EC2 in `/etc/recipe-lab/release-reader`, owned by root, group `recipe-lab-sandbox`, mode `0640`. Use a secure editor. Never put the value in a command, screenshot or issue. The reader is only for checking GitHub and retrieving the small artifact.

From the reviewed, detached manual checkout, keep the downloaded `release-evidence.json` in a separate protected directory. Set `evidence` to its full file path. Use the verified runtime IDs from step 3. The initial pins below come from the existing environment file without copying the proxy secret.

```bash
set -euo pipefail
root=/opt/recipe-lab
release="$(readlink -f "$root/current")"
test -L "$root/current"
test "$release" = "$root/releases/$(sudo git -C "$release" rev-parse HEAD)"
test "$(sudo systemctl show recipe-lab-portfolio-sandbox.service -p ActiveState --value)" = inactive
test ! -e "$root/automatic"
test ! -e "$root/.enable-automatic"
sudo install -d -o root -g root -m 0755 "$root/tooling/auto"
sudo install -m 0644 "$release/scripts/check_portfolio_host.py" \
  "$release/scripts/activate_portfolio_release.py" \
  "$release/scripts/portfolio_release_source.py" "$root/tooling/auto/"
sudo install -o root -g recipe-lab-sandbox -m 0640 "$evidence" "$release/.git/recipe-lab-release.json"
sudo python3 -I - "$release" <<'PY'
import re
import sys
from pathlib import Path

lines = Path("/etc/recipe-lab/sandbox.env").read_text().splitlines()
with (Path(sys.argv[1]) / ".git/recipe-lab-images.env").open("x") as pins:
    for role in ("BACKEND", "FRONTEND"):
        key = "RECIPE_LAB_" + role + "_IMAGE_ID"
        (line,) = [s for s in lines if s.startswith(key + "=")]
        if not re.fullmatch(key + "=sha256:[a-f0-9]{64}", line):
            raise SystemExit("Invalid runtime pin")
        print(line, file=pins)
PY
sudo chmod 0644 "$release/.git/recipe-lab-images.env"
sudo install -d -o recipe-lab-sandbox -g recipe-lab-sandbox -m 0750 "$root/automatic"
sudo ln -s "$release" "$root/automatic/current"
sudo ln -s "$root/automatic/current" "$root/.enable-automatic"
sudo mv -T "$root/.enable-automatic" "$root/current"
unit=recipe-lab-portfolio-sandbox.service
check=recipe-lab-release-check.service
sudo install -m 0644 "$release/deploy/systemd/$check" "/etc/systemd/system/$check"
sudo install -D -m 0644 "$release/deploy/systemd/automatic-release.ini" \
  "/etc/systemd/system/$unit.d/30-automatic-release.conf"
sudo systemctl daemon-reload
sudo systemd-analyze verify "/etc/systemd/system/$unit" "/etc/systemd/system/$check"
sudo systemctl start "$unit"
```

The [optional drop-in](../deploy/systemd/automatic-release.ini) runs the supervisor once per generation. Systemd rereads the selected image file before starting the supervisor and restarts it after clean expiry. The original exit code 78 still prevents restart. Manual service stops remain stopped.

Verify readiness and compare the [host snapshot](../scripts/check_portfolio_host.py) with the recorded IDs. Run the installed copy as the service user.

```bash
sudo -u recipe-lab-sandbox -- /usr/bin/python3 -I -B /opt/recipe-lab/tooling/auto/check_portfolio_host.py
```

Set the GitHub repository Actions variable `RECIPE_LAB_AUTO_DEPLOY` to `true` only after verifying the baseline. Exercise a subsequent application-only merge and observe replacement under staging protection before reopening the route. Follow [hosted certification](portfolio-sandbox-deployment.md#8-complete-hosted-certification) and record the selected commit, image digests, readiness and expiry. An approved publication alone cannot prove activation.

## If an update fails

Alert the operator on an automatic release rejection, failure of either unit, overdue disposal or missing readiness. A failed check leaves the prior selection in place. The supervisor waits for the check to finish and independently checks for leftovers before serving. After the switch, a startup failure requires operator review. Never clear a fail-stop marker automatically.

If a host crash leaves an unselected checkout in `automatic/<sha>`, the selector refuses to overwrite it. Pause updates and verify that neither the service nor a rollback reference uses it. Check the detached HEAD and release record against that exact name. Move only the verified orphan aside for inspection before retrying.

To pause selection, remove the repository opt-in and move the reader out of its configured path. Keep the drop-in while the active release uses its own pins. For a rollback, keep traffic protected, follow [planned rollback](portfolio-sandbox-deployment.md#planned-rollback), remove the drop-in and reload systemd only after restoring the matched manual checkout and environment file. Confirm both runtime IDs before reopening. Preserve the prior release until the replacement is verified. Review disk usage and retire only identified unused application checkouts and images. Never prune shared Docker resources.
