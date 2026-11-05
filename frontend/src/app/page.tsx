import { redirect } from "next/navigation";

export default function RootPage(): ReturnType<typeof redirect> {
  redirect("/tasks");
}
