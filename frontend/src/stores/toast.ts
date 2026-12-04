import { reactive } from "vue";

export type Toast = { id: number; text: string; kind: "ok" | "err" | "info" };

let seq = 1;

export const toastState = reactive({ items: [] as Toast[] });

function push(text: string, kind: Toast["kind"]) {
  const id = seq++;
  toastState.items.push({ id, text, kind });
  setTimeout(() => {
    const index = toastState.items.findIndex((item) => item.id === id);
    if (index >= 0) toastState.items.splice(index, 1);
  }, 3800);
}

export const toast = {
  ok: (text: string) => push(text, "ok"),
  err: (text: string) => push(text, "err"),
  info: (text: string) => push(text, "info"),
};
