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
      <div className="rounded-md border border-dashed border-border p-6 text-center text-sm text-muted-foreground">
        Query returned 0 rows under the active RLS scope.
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div className="relative max-w-xs flex-1">
          <Search
            className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground"
            aria-hidden="true"
          />
          <input
            type="search"
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              setPage(0);
            }}
            placeholder="Filter result rows..."
            aria-label="Filter query result rows"
            className="h-8 w-full rounded-md border border-border bg-background pr-3 pl-8 text-xs text-foreground placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          />
        </div>
        <p className="text-xs text-muted-foreground">
          Showing {sortedRows.length.toLocaleString()} of{" "}
          {dataRows.row_count.toLocaleString()} rows
        </p>
      </div>

      <div className="overflow-x-auto rounded-md border border-border">
        <table className="w-full border-collapse text-left text-xs">
          <thead className="bg-muted/70 text-muted-foreground">
            <tr>
              {dataRows.columns.map((col) => {
                const isSorted = sortCol === col;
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
                    className="border-b border-border px-3 py-2 font-semibold whitespace-nowrap"
                  >
                    <button
                      type="button"
                      onClick={() => toggleSort(col)}
                      className={cn(
                        "inline-flex items-center gap-1 rounded-xs hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                        isSorted && "text-foreground",
                      )}
                    >
                      <span>{formatColumnHeader(col)}</span>
                      {isSorted ? (
                        sortDir === "asc" ? (
                          <ArrowUp className="h-3 w-3" aria-hidden="true" />
                        ) : (
                          <ArrowDown className="h-3 w-3" aria-hidden="true" />
                        )
                      ) : (
                        <ArrowUpDown
                          className="h-3 w-3 opacity-50"
                          aria-hidden="true"
                        />
                      )}
                    </button>
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody className="divide-y divide-border bg-card">
            {visibleRows.length === 0 ? (
              <tr>
                <td
                  colSpan={dataRows.columns.length}
                  className="px-3 py-6 text-center text-muted-foreground"
                >
                  No rows match &ldquo;{search}&rdquo;.
                </td>
              </tr>
            ) : (
              visibleRows.map((row, rowIdx) => (
                <tr
                  key={`${safePage}-${rowIdx}`}
                  className="transition-colors hover:bg-muted/40"
                >
                  {dataRows.columns.map((col) => {
                    const raw = row[col];
                    const isNum = typeof raw === "number";
                    return (
                      <td
                        key={col}
                        className={cn(
                          "px-3 py-2 whitespace-nowrap text-foreground",
                          isNum && "font-mono tabular-nums",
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
        <div className="flex items-center justify-between text-xs text-muted-foreground">
          <span>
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
              <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
              Prev
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={safePage >= totalPages - 1}
              onClick={() => setPage((p) => Math.min(totalPages - 1, p + 1))}
              aria-label="Next table page"
            >
              Next
              <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
