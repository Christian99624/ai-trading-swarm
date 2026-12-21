import { describe, expect, it } from "vitest";
import { errorText } from "./siteApi";

describe("errorText", () => {
  it("shows the server's own message", () => expect(errorText(400, "Неверный код")).toBe("Неверный код"));
  it("turns a validation list into words", () => expect(errorText(422, [{ loc: ["body"] }])).toMatch(/заполнено/));
  it("covers a dead server", () => expect(errorText(502, undefined)).toMatch(/не отвечает/));
});
