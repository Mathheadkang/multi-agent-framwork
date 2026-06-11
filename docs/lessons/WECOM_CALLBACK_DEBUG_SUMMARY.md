# WeCom Callback Debugging Retrospective

## 1. Symptoms

### 1.1 Initial Symptoms
- WeCom callback URL verification failed, or POST callbacks frequently returned `401 Unauthorized`.
- The gateway logs repeatedly showed:
  - `WeChat POST signature mismatch (legacy mode)`

### 1.2 Mid-Stage Symptoms
- The verification endpoint started returning `200`, but users still saw no bot reply.
- Gateway logs showed:
  - `n8n sink failed ... 404 Not Found (http://n8n:5678/webhook/gateway)`
  - `POST /outbound/send ... 502 Bad Gateway`

### 1.3 Final Blocking Error
- Gateway logs clearly showed:
  - `WeChat send error: errcode 60020, not allow to access from your ip`

---

## 2. Root Cause Analysis

### Root Cause A: Runtime Environment Drift (Primary cause of early 401 errors)
- `.env` had updated values, but the running `gateway` container still used stale values:
  - `WECHAT_TOKEN=changeme_wechat`
  - `WECHAT_ENCODING_AES_KEY=` (empty)
- The code fell back to legacy signature verification mode, causing a guaranteed signature mismatch and persistent 401 errors.

### Root Cause B: Incomplete Compose Service Definition (historical, now removed)
- The old `telegram-bot` service only had a build definition in override compose, without complete environment variable wiring in base compose.
- This triggered a `pydantic` required-field error: `telegram_bot_token Field required`.
- The repository now removes the standalone `telegram-bot` service. Telegram handling is unified under the gateway webhook adapter.

### Root Cause C: WeChat Routing Went Only to n8n (appeared as "not working")
- Plain WeChat messages originally only fell back to `n8n_sink`.
- The n8n webhook path was not active and returned 404.
- Even if callback verification returned 200, the AI reply pipeline was not reliably reached.

### Root Cause D: WeCom Outbound Target and API Semantics Mismatch
- Outbound logic followed public WeChat assumptions, not full WeCom requirements.
- The reply target should use `FromUserName` (the sender).
- `agentid` must be available (from env or `AgentID` in callback XML).

### Root Cause E: WeCom IP Allowlist Restriction (final blocker)
- Even with correct code flow, WeCom enforces trusted egress IP restrictions.
- The current egress IP was not allowlisted, so WeCom returned `errcode 60020`, causing `/outbound/send` to fail with 502.

---

## 3. Fixes Completed

### 3.1 Environment and Compose
- Services now load the root `.env` directly to reduce env drift risk.
- (Historical) `telegram-bot` baseline compose env wiring was once fixed.
- `telegram-bot` is now removed from deployment.
- Removed obsolete compose `version` warning noise.

### 3.2 Gateway Routing
- WeChat messages are now routed to both:
  - `n8n_sink`
  - `agent_sink`
- Even when n8n returns 404 temporarily, AI processing can continue.

### 3.3 WeCom Adapter Behavior
- Callback verification supports WeCom documented mode (`msg_signature + echostr/Encrypt`).
- Reply target now uses `FromUserName`.
- Outbound WeCom flow now uses:
  - token: `qyapi.weixin.qq.com/cgi-bin/gettoken`
  - send: `qyapi.weixin.qq.com/cgi-bin/message/send`
- `AgentID` can be passed through from callback XML with env fallback.

### 3.4 ai-agent Metadata Pass-through
- `ai-agent` now forwards inbound `metadata` to `gateway /outbound/send` for WeCom `agentid` support.

---

## 4. Verification Commands (Reusable)

### 4.1 Verify Runtime WeChat Environment
```bash
docker inspect my_services-gateway-1 --format '{{range .Config.Env}}{{println .}}{{end}}' | grep '^WECHAT_' | sort
```

### 4.2 Verify WeChat Callback Handling in Gateway
```bash
docker compose logs --no-color --tail=200 gateway | \
grep -E '/adapters/wechat/webhook|WeCom POST signature mismatch|WeChat POST signature mismatch|WeCom message decrypt failed'
```

### 4.3 Verify AI Pipeline and Outbound Failure Cause
```bash
docker compose logs --no-color --tail=220 gateway | \
grep -E '/outbound/send|Agent sink delivered|WeChat send error|n8n sink failed'

docker compose logs --no-color --tail=120 ai-agent | \
grep -E 'Running agent|Failed to send reply|POST /events'
```

---

## 5. Common Pitfalls to Remember

1. Updating `.env` does not guarantee the running container has refreshed env values.
2. `docker compose config` correctness does not prove running containers use the same values.
3. WeCom callback `200` does not mean outbound replies are healthy.
4. n8n 404 responses can create a false "no response" perception while AI may still be processing.
5. WeCom `errcode 60020` is an IP allowlist policy issue, not a local code bug.

---

## 6. Preventive Recommendations

1. Standardize startup routine:
   - Run `docker compose up -d --force-recreate gateway ai-agent`
   - Then verify with `docker inspect ... | grep '^WECHAT_'`
2. Add current deployment egress IP to WeCom trusted IP allowlist.
3. If egress IP may change:
   - move to a fixed public egress IP, or
   - add a stable outbound proxy layer.
4. If n8n is not used for now, route WeChat only to `agent_sink` to reduce 404 log noise.

---

## 7. Related Files Updated
- `docker-compose.yml`
- `docker-compose.override.yml`
- `gateway/app/router.py`
- `gateway/app/config.py`
- `gateway/app/adapters/wechat.py`
- `ai-agent/app/main.py`
- `.env.example`
- `get_started.md`
