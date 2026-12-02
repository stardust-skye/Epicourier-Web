"use server";

import { revalidatePath } from "next/cache";
import { cookies } from "next/headers";

import { isLocalDemoMode, LOCAL_DEMO_COOKIE } from "@/lib/local-demo-auth";
import { createClient } from "@/utils/supabase/server";

export async function logout() {
  if (isLocalDemoMode()) {
    const cookieStore = await cookies();
    cookieStore.delete(LOCAL_DEMO_COOKIE);
    revalidatePath("/", "layout");
    return { success: true };
  }

  const supabase = await createClient();
  const { error } = await supabase.auth.signOut();

  if (error) {
    return { error: { message: error.message } };
  }

  revalidatePath("/", "layout");
  return { success: true };
}
