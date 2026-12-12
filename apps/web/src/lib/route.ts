import { useEffect, useState } from "react";

// Routes live in the URL hash so the static host (GitHub Pages) never needs to know them.
export type Route = { name: "home" } | { name: "alert"; id: string } | { name: "monitor" };

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function parseRoute(hash: string): Route {
  const path = hash.replace(/^#\/?/, "");
  const [head, arg] = path.split("/");
  if (head === "alert" && arg && UUID.test(arg)) return { name: "alert", id: arg.toLowerCase() };
  if (head === "monitor") return { name: "monitor" };
  return { name: "home" };
}

export function href(r: Route): string {
  switch (r.name) {
    case "home":
      return "#/";
    case "alert":
      return `#/alert/${r.id}`;
    case "monitor":
      return "#/monitor";
  }
}

export function useRoute(): Route {
  const [route, setRoute] = useState(() => parseRoute(window.location.hash));
  useEffect(() => {
    const on = () => {
      setRoute(parseRoute(window.location.hash));
      window.scrollTo(0, 0);
    };
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return route;
}
