"use server";

import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";
import { cookies } from "next/headers";

import {
  isLocalDemoMode,
  LOCAL_DEMO_COOKIE,
} from "@/lib/local-demo-auth";
import { createClient } from "@/utils/supabase/server";

export async function login(formData: { email?: string; password?: string }) {
  if (isLocalDemoMode()) {
    if (
      formData.email !== "demo@epicourier.local" ||
      formData.password !== "demo123"
    ) {
      return { error: "Use demo@epicourier.local and demo123 for local demo sign-in." };
    }

    const cookieStore = await cookies();
    cookieStore.set(LOCAL_DEMO_COOKIE, "true", {
      httpOnly: true,
      sameSite: "lax",
      secure: process.env.NODE_ENV === "production",
      path: "/",
      maxAge: 60 * 60 * 24,
    });

    revalidatePath("/", "layout");
    redirect("/dashboard/inventory");
  }

  const supabase = await createClient();

  // type-casting here for convenience
  // in practice, you should validate your inputs
  const data = {
    email: formData?.email as string,
    password: formData?.password as string,
  };

  const { error } = await supabase.auth.signInWithPassword(data);

  if (error) {
    return { error: error.message };
  }

  revalidatePath("/", "layout");
  redirect("/dashboard/recipes");
}
