# football-weather
Visualizing uncertainty in the weather forecast, for NFL games.

## Keeping the site updated

The site is built by [`.github/workflows/pages.yml`](.github/workflows/pages.yml) and
published to GitHub Pages. Every run checks which RRFS run each game should use. If
nothing has changed since the live site was built, the run stops after about a minute
without deploying.

The workflow has an hourly `schedule:` trigger, but GitHub only runs scheduled workflows
on a best-effort basis: runs can start late or not at all. An external timer service
([cron-job.org](https://cron-job.org), free) is a more reliable way to start the
workflow every hour. Keep the `schedule:` trigger as a backup.

### 1. Create a GitHub token

1. On GitHub: **Settings → Developer settings → Personal access tokens → Fine-grained
   tokens → Generate new token**.
2. **Repository access:** *Only select repositories* → `football-weather`.
3. **Permissions → Repository permissions → Actions:** *Read and write*. Leave every
   other permission at *No access*.
4. Set an expiration date and copy the token. GitHub shows it only once.

This token can only start and cancel workflows in this one repo. Don't commit it
anywhere; it belongs only in cron-job.org.

### 2. Create the cron job

At cron-job.org, create a job with:

| Setting | Value |
|---|---|
| URL | `https://api.github.com/repos/shepardwx/football-weather/actions/workflows/pages.yml/dispatches` |
| Schedule | Every hour, at minute 17 |
| Request method (Advanced) | `POST` |
| Headers (Advanced) | `Accept: application/vnd.github+json`<br>`Authorization: Bearer <your token>`<br>`X-GitHub-Api-Version: 2022-11-28` |
| Request body (Advanced) | `{"ref":"main"}` |

A successful call returns **HTTP 204** with an empty body. Turn on cron-job.org's
failure notifications so you hear about it if the token expires (GitHub then
returns 401).

### 3. Test it

Run the same request by hand, then look for a new run on the **Actions** tab:

```sh
curl -i -X POST \
  -H "Accept: application/vnd.github+json" \
  -H "Authorization: Bearer $TOKEN" \
  -H "X-GitHub-Api-Version: 2022-11-28" \
  https://api.github.com/repos/shepardwx/football-weather/actions/workflows/pages.yml/dispatches \
  -d '{"ref":"main"}'
```

To rebuild even when nothing changed (for example, after changing the plot style), use
the body `{"ref":"main","inputs":{"force":"true"}}`, or tick **force** under
**Actions → Build forecast site → Run workflow**.

### When the token expires

Generate a new token as in step 1 and paste it into the job's `Authorization` header.
Until then, the backup `schedule:` trigger is the only thing starting the workflow.
