import { type NextRequest } from "next/server";
import { NextResponse } from "next/server";
import { hasLocalDemoSession, LOCAL_DEMO_COOKIE } from "./lib/local-demo-auth";
import { updateSession } from "./utils/supabase/middleware";

export async function middleware(request: NextRequest) {
  if (process.env.LOCAL_DEMO_MODE === "true") {
    const path = request.nextUrl.pathname;
    const isPublicPath =
      path.startsWith("/signin") ||
      path.startsWith("/signup") ||
      path.startsWith("/auth") ||
      path.startsWith("/error");

    if (path.startsWith("/api/") || isPublicPath) {
      return NextResponse.next();
    }

    if (!hasLocalDemoSession(request.cookies.get(LOCAL_DEMO_COOKIE)?.value)) {
      const signInUrl = request.nextUrl.clone();
      signInUrl.pathname = "/signin";
      return NextResponse.redirect(signInUrl);
    }

    return NextResponse.next();
  }

  return await updateSession(request);
}

export const config = {
  matcher: [
    /*
     * Match all request paths except for the ones starting with:
     * - _next/static (static files)
     * - _next/image (image optimization files)
     * - favicon.ico (favicon file)
     * Feel free to modify this pattern to include more paths.
     */
    "/((?!landing|signup|signin|_next/static|_next/image|favicon.ico|.*\\.(?:svg|png|jpg|jpeg|gif|webp)$).*)",
  ],
};
