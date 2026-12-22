import { describe, expect, it } from "vitest";
import { errorText, tradesWord } from "./siteApi";

describe("errorText", () => {
  it("shows the server's own message", () => expect(errorText(400, "Неверный код")).toBe("Неверный код"));
  it("turns a validation list into words", () => expect(errorText(422, [{ loc: ["body"] }])).toMatch(/заполнено/));
  it("covers a dead server", () => expect(errorText(502, undefined)).toMatch(/не отвечает/));
});

it("counts trades in Russian", () => {
  expect([1, 2, 5, 11, 12, 21, 22, 111].map(tradesWord)).toEqual(
    ["1 сделка", "2 сделки", "5 сделок", "11 сделок", "12 сделок", "21 сделка", "22 сделки", "111 сделок"]);
});
