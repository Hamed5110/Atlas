import { redirect } from "next/navigation";

/** Legacy route — desk lives under Settings with channel config. */
export default function AllocationWhatsAppRedirectPage() {
  redirect("/settings#allocation-whatsapp-settings");
}
