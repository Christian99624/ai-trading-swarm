import type { Metadata } from "next";
import { Profile } from "@/components/site/Profile";

export const metadata: Metadata = { title: "Профиль" };

export default function Page() {
  return <Profile />;
}
