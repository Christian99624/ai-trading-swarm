import type { Metadata } from "next";
import { RatingPage } from "@/components/site/Rating";

export const metadata: Metadata = { title: "Рейтинг стратегий" };

export default function Page() {
  return <RatingPage />;
}
