import { create } from "zustand";
import { type AvatarLook, type Me, site } from "./siteApi";

interface MeState {
  /** Null while loading, and when the accounts service is not in front of the dashboard (local run, SSH tunnel). */
  me: Me | null;
  /** The first call wins: the menu, the phone bar and the settings page share one answer. */
  load: () => Promise<void>;
  setMe: (me: Me) => void;
  saveAvatar: (look: AvatarLook) => Promise<void>;
}

let loading: Promise<void> | null = null;

export const useMe = create<MeState>((set, get) => ({
  me: null,
  load: () => (loading ??= site.me().then((me) => set({ me }), () => { loading = null; })),
  setMe: (me) => set({ me }),
  saveAvatar: async (look) => {
    const { avatar } = await site.setAvatar(look);
    const me = get().me;
    if (me) set({ me: { ...me, avatar } });
  },
}));
