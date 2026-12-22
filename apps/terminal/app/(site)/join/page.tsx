import type { Metadata } from "next";
import { JoinForm } from "@/components/site/JoinForm";
import { PlainPage } from "@/components/site/Shell";

export const metadata: Metadata = { title: "Регистрация" };

export default function Page() {
  return <PlainPage><div className="form-page"><JoinForm /></div></PlainPage>;
}
