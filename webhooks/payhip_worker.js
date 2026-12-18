export default {
  async fetch(request, env) {
    if (request.method !== "POST") {
      return new Response("Method Not Allowed", { status: 405 });
    }

    // 1. Verify webhook secret header or query token
    const providedToken =
      request.headers.get("x-payhip-signature") ||
      request.headers.get("x-webhook-secret") ||
      new URL(request.url).searchParams.get("token") ||
      "";

    if (!env.PAYHIP_WEBHOOK_SECRET || providedToken !== env.PAYHIP_WEBHOOK_SECRET) {
      return new Response("Unauthorized", { status: 401 });
    }

    let rawBody = "";
    let payload = null;
    try {
      rawBody = await request.text();
      payload = JSON.parse(rawBody);
    } catch (err) {
      await safeLogDeadLetter(env, "payhip_worker", "INVALID_JSON", rawBody, String(err));
      return new Response("Invalid JSON", { status: 400 });
    }

    try {
      const event = normalizePayhipEvent(payload);
      if (!event.Order_ID) {
        await safeLogDeadLetter(env, "payhip_worker", "MISSING_ORDER_ID", rawBody, "Order_ID missing");
        return new Response("Missing Order_ID", { status: 422 });
      }

      // Forward to Apps Script / Sheets relay endpoint configured in Cloudflare Worker secrets
      if (!env.SHEETS_RELAY_URL || !env.SHEETS_RELAY_TOKEN) {
        return new Response("Relay not configured", { status: 500 });
      }

      const relayRes = await fetch(env.SHEETS_RELAY_URL, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Authorization": `Bearer ${env.SHEETS_RELAY_TOKEN}`,
        },
        body: JSON.stringify({
          action: "record_payhip_event",
          event,
        }),
      });

      if (!relayRes.ok) {
        const errText = await relayRes.text();
        await safeLogDeadLetter(env, "payhip_worker", event.Order_ID, rawBody, `Relay ${relayRes.status}: ${errText}`);
        return new Response("Upstream relay error", { status: 502 });
      }

      const result = await relayRes.json().catch(() => ({ ok: true }));
      return new Response(JSON.stringify({ ok: true, order_id: event.Order_ID, relay: result }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    } catch (err) {
      await safeLogDeadLetter(env, "payhip_worker", payload?.sale_id || payload?.order_id || "UNKNOWN", rawBody, String(err));
      return new Response("Worker error", { status: 500 });
    }
  },
};

function normalizePayhipEvent(payload) {
  const rawType = String(payload.event || payload.type || "order").toLowerCase();
  const eventType = rawType.includes("refund") ? "refund" : "order";

  const orderId = String(
    payload.sale_id || payload.order_id || payload.id || ""
  ).trim();

  const productId = String(
    payload.product_id || payload.product_permalink || payload.product_title || ""
  ).trim();

  // Extract UTMs from explicit fields or checkout/referrer URL if present
  const candidateUrl =
    payload.utm_url || payload.checkout_url || payload.referrer || payload.landing_url || "";
  const parsedParams = extractUtmParams(candidateUrl);

  const utmSource = String(payload.utm_source || parsedParams.utm_source || "").trim();
  const utmCampaign = String(payload.utm_campaign || parsedParams.utm_campaign || "").trim();
  const utmContent = String(payload.utm_content || parsedParams.utm_content || "").trim();

  const amount = String(payload.amount ?? payload.price ?? "0").trim();
  const attributed = eventType === "order" && utmSource === "threads_agent" ? "TRUE" : "FALSE";
  const createdAt = String(payload.created_at || payload.timestamp || new Date().toISOString());

  return {
    Order_ID: orderId,
    Event_Type: eventType,
    Product_ID: productId,
    UTM_Source: utmSource,
    UTM_Campaign: utmCampaign,
    UTM_Content: utmContent,
    Amount: amount,
    Attributed_Thread_Sale: attributed,
    Created_At: createdAt,
  };
}

function extractUtmParams(rawUrl) {
  if (!rawUrl) return {};
  try {
    const u = new URL(rawUrl);
    return {
      utm_source: u.searchParams.get("utm_source") || "",
      utm_campaign: u.searchParams.get("utm_campaign") || "",
      utm_content: u.searchParams.get("utm_content") || "",
    };
  } catch {
    return {};
  }
}

async function safeLogDeadLetter(env, source, refId, rawBody, error) {
  if (!env.SHEETS_RELAY_URL || !env.SHEETS_RELAY_TOKEN) return;
  try {
    await fetch(env.SHEETS_RELAY_URL, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Authorization": `Bearer ${env.SHEETS_RELAY_TOKEN}`,
      },
      body: JSON.stringify({
        action: "log_dead_letter",
        entry: {
          Source: source,
          Ref_ID: String(refId).slice(0, 120),
          Payload_Summary: String(rawBody).slice(0, 500),
          Error: String(error).slice(0, 500),
          Timestamp: new Date().toISOString(),
        },
      }),
    });
  } catch {
    // Avoid throwing inside error handler
  }
}
