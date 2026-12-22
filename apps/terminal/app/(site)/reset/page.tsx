import type { Metadata } from "next";
import { ResetForm } from "@/components/site/ResetForm";
import { PlainPage } from "@/components/site/Shell";

export const metadata: Metadata = { title: "Новый пароль" };

export default function Page() {
  return <PlainPage><div className="form-page"><ResetForm /></div></PlainPage>;
}
