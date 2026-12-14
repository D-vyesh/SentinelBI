/**
 * Purpose:
 *   Interactive, accessible SortableDataTable with column sorting, search filtering,
 *   and client-side pagination for large BI query result sets.
 */
import { useMemo, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  ChevronLeft,
  ChevronRight,
  Search,
} from "lucide-react";

import { Button } from "@/components/ui/button";
import { formatCellValue, formatColumnHeader } from "@/lib/chartBuilder";
import { cn } from "@/lib/utils";
import type { DataRowsData } from "@/types/sse";

interface SortableDataTableProps {
  dataRows: DataRowsData;
  pageSize?: number;
}

type SortDirection = "asc" | "desc";

function compareValues(
  a: string | number | boolean | null | undefined,
  b: string | number | boolean | null | undefined,
  dir: SortDirection,
): number {
  const mult = dir === "asc" ? 1 : -1;
  if (a == null && b == null) return 0;
  if (a == null) return 1;
  if (b == null) return -1;
  if (typeof a === "number" && typeof b === "number") {
    return (a - b) * mult;
  }
  if (typeof a === "boolean" && typeof b === "boolean") {
    return (Number(a) - Number(b)) * mult;
  }
  return (
    String(a).localeCompare(String(b), undefined, {
      numeric: true,
      sensitivity: "base",
    }) * mult
  );
}

export function SortableDataTable({
  dataRows,
  pageSize = 12,
}: SortableDataTableProps): React.ReactElement {
  const [search, setSearch] = useState("");
  const [sortCol, setSortCol] = useState<string | null>(null);
  const [sortDir, setSortDir] = useState<SortDirection>("desc");
  const [page, setPage] = useState(0);

  const filteredRows = useMemo(() => {
    const query = search.trim().toLowerCase();
    if (!query) return dataRows.rows;
    return dataRows.rows.filter((row) =>
      dataRows.columns.some((col) => {
        const val = row[col];
        return val != null && String(val).toLowerCase().includes(query);
      }),
    );
  }, [dataRows.columns, dataRows.rows, search]);

  const sortedRows = useMemo(() => {
    if (!sortCol) return filteredRows;
    return [...filteredRows].sort((a, b) =>
      compareValues(a[sortCol], b[sortCol], sortDir),
    );
  }, [filteredRows, sortCol, sortDir]);

  const totalPages = Math.max(1, Math.ceil(sortedRows.length / pageSize));
  const safePage = Math.min(page, totalPages - 1);
  const visibleRows = sortedRows.slice(
    safePage * pageSize,
    safePage * pageSize + pageSize,
  );

  const numericColumns = useMemo(() => {
    const set = new Set<string>();
    for (const col of dataRows.columns) {
      const sample = dataRows.rows.find((row) => row[col] != null)?.[col];
      if (typeof sample === "number") set.add(col);
    }
    return set;
  }, [dataRows.columns, dataRows.rows]);

  function toggleSort(column: string): void {
    setPage(0);
    if (sortCol === column) {
      setSortDir((prev) => (prev === "asc" ? "desc" : "asc"));
    } else {
      setSortCol(column);
      setSortDir("desc");
    }
  }

  if (dataRows.rows.length === 0) {
    return (
      <div className="rounded-xl border border-dashed border-line-strong/80 px-6 py-8 text-center text-[0.8125rem] text-ink-3">
        The query returned no rows for your access scope.
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div className="relative w-full sm:max-w-xs">
          <Search
            className="pointer-events-none absolute top-1/2 left-3 size-3.5 -translate-y-1/2 text-ink-4"
            aria-hidden="true"
          />
          <input
            type="search"
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              setPage(0);
            }}
            placeholder="Filter rows"
            aria-label="Filter query result rows"
            className="h-9 w-full rounded-lg border border-line-strong/80 bg-surface pr-3 pl-8.5 text-[0.8125rem] text-ink shadow-hairline transition-[border-color,box-shadow] placeholder:text-ink-4 hover:border-line-strong focus-visible:border-verdigris/50 focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-verdigris/15"
          />
        </div>
        <p className="text-xs text-ink-3 tabular">
          {sortedRows.length === dataRows.row_count
            ? `${dataRows.row_count.toLocaleString()} rows`
            : `${sortedRows.length.toLocaleString()} of ${dataRows.row_count.toLocaleString()} rows`}
        </p>
      </div>

      <div
        className="scroll-thin overflow-x-auto rounded-xl border border-line"
        role="region"
        aria-label="Query result rows"
        tabIndex={0}
      >
        <table className="w-full border-collapse text-left text-[0.8125rem]">
          <thead className="bg-surface-sunken">
            <tr>
              {dataRows.columns.map((col) => {
                const isSorted = sortCol === col;
                const isNum = numericColumns.has(col);
                return (
                  <th
                    key={col}
                    scope="col"
                    aria-sort={
                      isSorted
                        ? sortDir === "asc"
                          ? "ascending"
                          : "descending"
                        : "none"
                    }
                    className={cn(
                      "border-b border-line px-3.5 py-2.5 text-xs font-medium whitespace-nowrap text-ink-3",
                      isNum && "text-right",
                    )}
                  >
                    <button
                      type="button"
                      onClick={() => toggleSort(col)}
                      className={cn(
                        "inline-flex items-center gap-1 rounded-md transition-colors hover:text-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-verdigris",
                        isNum && "flex-row-reverse",
                        isSorted && "text-ink",
                      )}
                    >
                      <span>{formatColumnHeader(col)}</span>
                      {isSorted ? (
                        sortDir === "asc" ? (
                          <ArrowUp className="size-3 text-verdigris" aria-hidden="true" />
                        ) : (
                          <ArrowDown className="size-3 text-verdigris" aria-hidden="true" />
                        )
                      ) : (
                        <ArrowUpDown className="size-3 opacity-40" aria-hidden="true" />
                      )}
                    </button>
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody className="divide-y divide-line/70 bg-surface">
            {visibleRows.length === 0 ? (
              <tr>
                <td
                  colSpan={dataRows.columns.length}
                  className="px-3.5 py-8 text-center text-ink-3"
                >
                  No rows match &ldquo;{search}&rdquo;.
                </td>
              </tr>
            ) : (
              visibleRows.map((row, rowIdx) => (
                <tr
                  key={`${safePage}-${rowIdx}`}
                  className="transition-colors hover:bg-verdigris-soft/35"
                >
                  {dataRows.columns.map((col) => {
                    const raw = row[col];
                    const isNum = typeof raw === "number";
                    return (
                      <td
                        key={col}
                        className={cn(
                          "px-3.5 py-2.5 whitespace-nowrap text-ink",
                          (isNum || numericColumns.has(col)) && "text-right tabular",
                        )}
                      >
                        {formatCellValue(raw)}
                      </td>
                    );
                  })}
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {totalPages > 1 && (
        <div className="flex items-center justify-between gap-3 text-xs text-ink-3">
          <span className="tabular">
            Page {safePage + 1} of {totalPages}
          </span>
          <div className="flex items-center gap-1.5">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={safePage === 0}
              onClick={() => setPage((p) => Math.max(0, p - 1))}
              aria-label="Previous table page"
            >
              <ChevronLeft aria-hidden="true" />
              <span className="hidden sm:inline">Previous</span>
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={safePage >= totalPages - 1}
              onClick={() => setPage((p) => Math.min(totalPages - 1, p + 1))}
              aria-label="Next table page"
            >
              <span className="hidden sm:inline">Next</span>
              <ChevronRight aria-hidden="true" />
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
