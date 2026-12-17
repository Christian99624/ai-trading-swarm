"use client";

import { useEffect, useState } from "react";

/** Phone-sized viewport (matches Tailwind's `max-md:`, i.e. below 768px). */
export const MOBILE_QUERY = "(max-width: 767.98px)";

export function useIsMobile(): boolean {
  const [mobile, setMobile] = useState(false);
  useEffect(() => {
    const mq = window.matchMedia(MOBILE_QUERY);
    const on = () => setMobile(mq.matches);
    on();
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);
  return mobile;
}
