import http from "k6/http";
import { check, sleep } from "k6";

const baseURL = __ENV.API_BASE_URL || "http://localhost:8000";
const sessionCookie = __ENV.TELVYN_SESSION_COOKIE || "";
const csrfCookie = __ENV.TELVYN_CSRF_COOKIE || "";
const cookieHeader =
  __ENV.TELVYN_COOKIE ||
  (sessionCookie
    ? `telvyn_session=${sessionCookie}` +
      (csrfCookie ? `; telvyn_csrf=${csrfCookie}` : "")
    : "");
const csrfToken = __ENV.TELVYN_CSRF_TOKEN || "";
const conversationId = __ENV.TELVYN_CONVERSATION_ID || "";
const provider = __ENV.TELVYN_PROVIDER || "ollama";
const model = __ENV.TELVYN_MODEL || "llama3.2:3b";

export const options = {
  scenarios: {
    chat_streaming: {
      executor: "constant-vus",
      vus: Number(__ENV.VUS || 10),
      duration: __ENV.DURATION || "2m",
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.01"],
    http_req_duration: ["p(95)<3000"],
  },
  summaryTrendStats: ["avg", "p(50)", "p(95)", "p(99)", "max"],
};

export default function () {
  if (!cookieHeader || !csrfToken || !conversationId) {
    console.error(
      "Set TELVYN_COOKIE (or TELVYN_SESSION_COOKIE plus TELVYN_CSRF_COOKIE), TELVYN_CSRF_TOKEN, and TELVYN_CONVERSATION_ID.",
    );
    return;
  }

  const payload = JSON.stringify({
    content: "Summarize the deployment runbook in three bullets.",
    provider,
    model,
    use_knowledge: true,
  });

  const response = http.post(
    `${baseURL}/api/v1/conversations/${conversationId}/messages`,
    payload,
    {
      headers: {
        "Content-Type": "application/json",
        Accept: "text/event-stream",
        Cookie: cookieHeader,
        "X-CSRF-Token": csrfToken,
      },
      timeout: "120s",
    },
  );

  check(response, {
    "streaming endpoint accepted request": (res) => res.status === 200,
    "response contains SSE data": (res) => res.body.includes("event: delta"),
  });

  sleep(Number(__ENV.THINK_TIME || 1));
}