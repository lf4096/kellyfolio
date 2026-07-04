import {
	type Header,
	type Table as TanstackTable,
	flexRender,
} from "@tanstack/react-table"
import { ArrowUpDown, ChevronDown, ChevronUp } from "lucide-react"

import {
	Table,
	TableBody,
	TableCell,
	TableHead,
	TableHeader,
	TableRow,
} from "@/components/ui/table"
import { cn } from "@/lib/utils"

type ColumnMeta = { align?: "right" }

function alignClass(meta: unknown): string {
	return (meta as ColumnMeta | undefined)?.align === "right" ? "text-right" : ""
}

export function SortableTable<T>({ table }: { table: TanstackTable<T> }) {
	return (
		<Table>
			<TableHeader>
				{table.getHeaderGroups().map((g) => (
					<TableRow key={g.id}>
						{g.headers.map((h) => (
							<SortableHead key={h.id} header={h} />
						))}
					</TableRow>
				))}
			</TableHeader>
			<TableBody>
				{table.getRowModel().rows.map((row) => (
					<TableRow key={row.id}>
						{row.getVisibleCells().map((cell) => (
							<TableCell
								key={cell.id}
								className={alignClass(cell.column.columnDef.meta)}
							>
								{flexRender(cell.column.columnDef.cell, cell.getContext())}
							</TableCell>
						))}
					</TableRow>
				))}
			</TableBody>
		</Table>
	)
}

function SortableHead<T>({ header }: { header: Header<T, unknown> }) {
	const col = header.column
	const canSort = col.getCanSort()
	const dir = col.getIsSorted() // 'asc' | 'desc' | false
	const align = alignClass(col.columnDef.meta)

	return (
		<TableHead className={cn("px-2", align)}>
			{canSort ? (
				<button
					type="button"
					onClick={col.getToggleSortingHandler()}
					className={cn(
						"inline-flex select-none items-center gap-1 hover:text-foreground transition-colors",
						align === "text-right" && "ml-auto",
					)}
				>
					{flexRender(col.columnDef.header, header.getContext())}
					{dir === "asc" ? (
						<ChevronUp className="h-3 w-3" />
					) : dir === "desc" ? (
						<ChevronDown className="h-3 w-3" />
					) : (
						<ArrowUpDown className="h-3 w-3 opacity-40" />
					)}
				</button>
			) : (
				flexRender(col.columnDef.header, header.getContext())
			)}
		</TableHead>
	)
}
