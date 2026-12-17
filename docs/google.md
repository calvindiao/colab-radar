# Google and macOS setup

The source launcher automatically uses `.venv/bin/python` when present. The optional Google dependencies are only needed for account access and supervised live tests. From a fresh checkout on macOS, with a current Python and a trusted copy of the code, run

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[google]'
./colab-radar demo
```

For an environment with uv, `uv venv --python 3.12 .venv` and `uv pip install --python .venv/bin/python -e '.[google]'` are equivalent. Do not replace an existing environment while the worker is active.

## Read-only first

1. Use your own [Google Cloud project](https://console.cloud.google.com/) and enable the [Colab API](https://developers.google.com/colab/api/reference/rest), service `colaboratory.googleapis.com`. Check project quotas and access requirements. This is the consumer Colab API.
2. Configure Google Auth Platform branding, audience, test users if applicable, and data access. The proposed app display name is **GPU Radar for Google Colab**. Do not imply affiliation with Google. See [Google's branding guidance](https://support.google.com/cloud/answer/15549049).
3. Create a [Desktop OAuth client](https://developers.google.com/identity/protocols/oauth2/native-app). Keep the downloaded JSON outside this checkout. Authorize in your system browser. The app uses a random local callback port, state and PKCE. It stores the refresh credential in the macOS login Keychain. Do not paste credentials into a chat, issue, shell command or log.
4. On your Mac, install the desktop client once outside the repository. Use the downloaded file in place of the example path. The commands below preserve any existing configuration.

```sh
config="$HOME/Library/Application Support/Colab Radar"
mkdir -p "$config"
if [ ! -e "$config/desktop-client.json" ] && [ ! -L "$config/desktop-client.json" ]; then
    install -m 600 /path/to/desktop-client.json "$config/desktop-client.json"
fi
```

Double-click **Sign in with Google.command** or press **S** in the menu. The browser opens for read-only authorization. After approval, Radar checks eligibility. Use **G → 1** from the offline menu to check again without signing in. For a one-time override, use `login --client FILE`. Only supply `--quota-project PROJECT_ID` on login if your project requires it and your account can use it.

```sh
./colab-radar login
./colab-radar account
./colab-radar plan --gpu A100
```

The initial scope is `https://www.googleapis.com/auth/colaboratory.readonly`. The [subscription](https://developers.google.com/colab/api/reference/rest/v1beta/TopLevel/getSubscription) and [eligible GPU specs](https://developers.google.com/colab/api/reference/rest/v1beta/runtimespecs/list) are queried separately. The tier describes the Colab subscription. It does not identify the Google AI plan. An eligible model can still be unavailable, and HIGHMEM does not establish GPU memory capacity. The public interface does not provide a CU balance. External OAuth projects in Testing can issue [refresh tokens that expire after seven days](https://developers.google.com/identity/protocols/oauth2#expiration).

## Supervised live test only

This code path has been exercised with controlled API responses. Do not assume a cloud notebook will attach to a runtime created by the API. The user must be able to identify, use and end the same runtime manually. No public release should enable unattended live use until that flow is tested.

Management requires `https://www.googleapis.com/auth/colaboratory`, including for [listing runtimes](https://developers.google.com/colab/api/reference/rest/v1beta/runtimes/list). This permission covers other runtimes in your account. Local checks limit which instance Radar will release. Sign in with management access only for a supervised test.

```sh
./colab-radar login --manage
./colab-radar notify-test
./colab-radar agent install
./colab-radar agent status
```

Installing the per-user LaunchAgent registers the current Python interpreter and checkout. It loads at login and gets a chance to run about once a minute. It requires no administrator privileges. Check that `current`, `loaded` and `healthy` are true after the first tick. If not, check that macOS permits the worker to access the checkout and interpreter. A path inside a protected folder may be inaccessible to a background service. Keep this checkout trusted and stable. Reinstall after moving it or changing interpreters.

Start with one explicit attempt. Review the summary before typing `WAIT`. No live attempt is made by a plan.

```sh
./colab-radar plan --gpu A100 --attempts 1
./colab-radar wait --live --gpu A100 --attempts 1
./colab-radar status
./colab-radar events --follow
```

Exit the event stream with Control-C. This does not stop a task. The worker owns the remote request even if the terminal exits. A task may stop because a model is ineligible, a runtime already exists, a quota was reached, or the service returned an ambiguous response. The project does not use private APIs, rotate accounts, simulate activity, run training code or bypass usage limits.

## Handoff

Only use `claim TASK_ID` on a ready task. The first successful claim cancels automatic release. Run `handoff TASK_ID` to verify the resource and display its exact name. This read-only step does not create a session or print any proxy URL or token.

A same-account client can use its own authorization to look up the exact resource. For example, a client with [Google's official Colab MCP](https://developers.google.com/colab/api/reference/mcp) can use [create_session](https://developers.google.com/colab/api/reference/mcp/tools_list/create_session) on the claimed runtime. Do not create another runtime if attachment fails. Use the original client's controls to end the claimed runtime when done. No browser deep link is assumed.

## Recovery

| Situation | Action |
| --- | --- |
| Still waiting | `cancel TASK_ID` stops future attempts. A pending request must be reconciled even after cancellation. |
| Ready and unclaimed | `release TASK_ID` requests a checked release. Deleting a runtime loses the files and sessions on it. |
| Claimed or activity detected | Check your client directly. Automatic deletion is disabled. |
| Creating or deleting | Check `status` and `events`. A lost response can leave a billable resource. Do not start another wait. |
| Review | Inspect the original account and end only an instance you have identified as safe to remove. After checking there are no pending allocations or instances, run `resolve TASK_ID --confirmed-gone`. This checks again and closes a local record without sending a delete request. |
| Lost credentials | Check active runtimes in Colab promptly. After the task reaches review, sign in again with the same account to inspect and resolve. The app does not transfer deletion rights to a new login. |
| Stop using Radar | Resolve open tasks and check all claimed instances first. Run `agent uninstall` and then `logout`. Logout removes the local credential. To revoke consent, use the security controls of your Google account. |

All commands in the table use the `./colab-radar` prefix. A local task ID never authorizes deletion of an arbitrary runtime name. Neither a lost [create](https://developers.google.com/colab/api/reference/rest/v1beta/runtimes/create) response nor a missing proxy credential proves release. [Expired proxy tokens can return 404](https://developers.google.com/colab/api/reference/mcp/tools_list/get_runtime). No deletion retry is made after an uncertain delete. The worker checks for confirmed absence using [runtimes.get](https://developers.google.com/colab/api/reference/rest/v1beta/runtimes/get).
