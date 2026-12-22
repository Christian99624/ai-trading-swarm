import type { Metadata } from "next";
import { LoginForm } from "@/components/site/LoginForm";
import { PlainPage } from "@/components/site/Shell";

export const metadata: Metadata = { title: "Вход" };

export default function Page() {
  return <PlainPage><div className="form-page"><LoginForm /></div></PlainPage>;
}
