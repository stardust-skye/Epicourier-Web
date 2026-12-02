export const LOCAL_DEMO_COOKIE = "epicourier_local_demo";
export const LOCAL_DEMO_USER_ID = "local-demo-user";

export function isLocalDemoMode(): boolean {
  return process.env.LOCAL_DEMO_MODE === "true";
}

export function hasLocalDemoSession(value: string | undefined): boolean {
  return value === "true";
}
