import { NextRequest, NextResponse } from "next/server";

// Forwards /api/* to the backend. When EIP_PROXY_SECRET is set (hosted deployment), it also tells the backend the
// visitor's IP address, proven by the shared secret, so rate limits and the audit log see the real visitor rather
// than this server. Without the secret, the plain rewrite in next.config.mjs is used (local development).
export function proxy(request: NextRequest) {
  const secret = process.env.EIP_PROXY_SECRET;
  const headers = new Headers(request.headers);
  headers.delete("x-eip-proxy-secret");
  headers.delete("x-eip-client-ip");
  if (!secret) return NextResponse.next({ request: { headers } });

  const api = process.env.EIP_API_URL || "http://127.0.0.1:8000";
  const ip = (request.headers.get("x-real-ip") || request.headers.get("x-forwarded-for")?.split(",")[0] || "").trim();
  headers.set("x-eip-proxy-secret", secret);
  if (ip) headers.set("x-eip-client-ip", ip);
  const target = new URL(request.nextUrl.pathname + request.nextUrl.search, api);
  return NextResponse.rewrite(target, { request: { headers } });
}

export const config = { matcher: "/api/:path*" };
