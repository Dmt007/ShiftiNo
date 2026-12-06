import {readFileSync} from "node:fs";

const config = new URL("../shiftino_platform/assets/sms-test-contact.json", import.meta.url);
export const smsTestContact = JSON.parse(readFileSync(config, "utf8"));

export function withTestRecipient(rows, parameters) {
  const isTestNumber = value => String(value ?? "")
    .replace(/[۰-۹]/g, digit => digit.charCodeAt(0) - 0x6f0)
    .replace(/[٠-٩]/g, digit => digit.charCodeAt(0) - 0x660)
    .replace(/[\s()-]/g, "")
    .replace(/^(?:\+98|0098)/, "0")
    .replace(/^9(\d{9})$/, "09$1") === smsTestContact.mobile;
  return [...rows.filter(row => !isTestNumber(row[0])), [smsTestContact.mobile, ...parameters]];
}
