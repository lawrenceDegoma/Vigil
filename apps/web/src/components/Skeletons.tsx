import { Dock, Sk } from "./bits";

// Bars on the bare page, shaped like what will load. No cards behind them.

function RowSk({ a = 150, b = 216 }: { a?: number; b?: number }) {
  return (
    <div style={{ display: "grid", gridTemplateColumns: "72px 1fr", marginTop: 22 }}>
      <Sk w={48} h={13} mt={2} />
      <span>
        <Sk w={a} />
        <Sk w={b} h={12} mt={9} />
      </span>
    </div>
  );
}

export function ListSkeleton() {
  return (
    <div aria-hidden="true">
      <Sk w={48} h={13} mt={10} />
      <RowSk />
      {[72, 120, 120].map((w, n) => (
        <div key={n} style={{ marginTop: 28, paddingTop: 16, borderTop: "1px solid var(--line)" }}>
          <Sk w={w} h={13} />
          <RowSk a={n % 2 ? 150 : 140} b={n % 2 ? 216 : 226} />
        </div>
      ))}
    </div>
  );
}

export function HomeSkeleton() {
  return (
    <>
      <main className="page" aria-busy="true" aria-label="Loading">
        <header className="topbar"><span className="brand">Vigil</span></header>
        <ListSkeleton />
      </main>
      <Dock>
        <div className="monitor-link" aria-hidden="true">
          <Sk w={22} h={22} />
          <span>
            <Sk w={70} h={15} />
            <Sk w={210} h={12} mt={8} />
          </span>
        </div>
      </Dock>
    </>
  );
}

/** The record while one alert loads: title lines, then rail rows. */
export function RecordSkeleton() {
  return (
    <div aria-busy="true" aria-label="Loading">
      <Sk w={110} h={13} mt={20} />
      <Sk w="80%" h={28} mt={18} />
      <Sk w={160} h={15} mt={16} />
      <div style={{ marginTop: 40 }}>
        {[180, 150, 200].map((w, n) => (
          <div key={n} style={{ display: "grid", gridTemplateColumns: "72px 22px 1fr", marginTop: n ? 26 : 0 }}>
            <Sk w={52} h={13} />
            <Sk w={11} h={11} />
            <Sk w={w} />
          </div>
        ))}
        <Sk w="100%" h={56} mt={22} block />
      </div>
    </div>
  );
}
