"use client";

import { useQuery } from "@tanstack/react-query";
import { BadgeCheck, CircleAlert, UserPlus } from "lucide-react";
import Link from "next/link";
import { motion } from "motion/react";

import { useAuth } from "@/lib/auth";
import { api } from "@/lib/api";
import { iniciais, numero } from "@/lib/format";
import type { CheckinsHoje } from "@/lib/tipos-integracoes";
import { cn } from "@/lib/utils";

import { LinhasEsqueleto, Secao, Vazio } from "./blocos";

function horaCurta(iso: string) {
  return new Date(iso).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
}

/** Check-ins do TotalPass de hoje. Só aparece se o estúdio usa o TotalPass (ou já houve check-in hoje). */
export function CheckinsTotalpass({ className }: { className?: string }) {
  const { pode } = useAuth();
  const liberado = pode("alunos.ver");
  const q = useQuery({
    queryKey: ["painel", "totalpass-checkins"],
    queryFn: () => api.get<CheckinsHoje>("/integracoes/totalpass/checkins-hoje"),
    enabled: liberado,
    refetchInterval: 30_000,
    refetchOnWindowFocus: true,
  });
  if (!liberado || q.isError || (q.data && !q.data.configurado)) return null;
  const d = q.data;

  return (
    <Secao
      titulo="Check-ins TotalPass hoje"
      descricao="Confirmados automaticamente pelo app do TotalPass"
      icone={BadgeCheck}
      className={className}
      acao={
        d && d.total > 0 ? (
          <span className="flex shrink-0 items-center gap-1.5 text-xs">
            <span className="rounded-full bg-success/10 px-2 py-0.5 font-semibold text-success-ink num">{numero(d.confirmados)}</span>
            {d.novos > 0 && (
              <span className="rounded-full bg-brand/10 px-2 py-0.5 font-semibold text-navy dark:text-brand num" title="Alunos novos cadastrados hoje">
                +{numero(d.novos)} novos
              </span>
            )}
          </span>
        ) : undefined
      }
    >
      {!d ? (
        <LinhasEsqueleto n={3} />
      ) : d.itens.length === 0 ? (
        <Vazio icone={BadgeCheck} texto="Nenhum check-in ainda hoje" dica="Quando um aluno fizer check-in no app do TotalPass, ele aparece aqui na hora." />
      ) : (
        <ul className="divide-y">
          {d.itens.map((c, i) => {
            const nome = c.aluno_nome ?? "Aluno TotalPass";
            const conteudo = (
              <>
                <span
                  className={cn(
                    "grid size-8 shrink-0 place-items-center rounded-full text-[11px] font-semibold",
                    c.confirmado ? "bg-success/15 text-success-ink" : "bg-danger/10 text-danger-ink",
                  )}
                  aria-hidden
                >
                  {iniciais(nome)}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="flex items-center gap-1.5 truncate text-sm font-medium">
                    <span className="truncate">{nome}</span>
                    {c.aluno_novo && (
                      <span className="inline-flex shrink-0 items-center gap-0.5 rounded-full bg-brand/10 px-1.5 py-0.5 text-[10px] font-semibold text-navy dark:text-brand">
                        <UserPlus className="size-3" /> novo
                      </span>
                    )}
                  </span>
                  <span className={cn("block truncate text-xs", c.confirmado ? "text-muted-foreground" : "text-danger-ink")} title={c.erro ?? undefined}>
                    {c.confirmado ? "Check-in confirmado" : (c.erro ?? "Não confirmado")}
                  </span>
                </span>
                <span className="flex shrink-0 items-center gap-1 text-xs text-muted-foreground num">
                  {!c.confirmado && <CircleAlert className="size-3.5 text-danger-ink" />}
                  {horaCurta(c.em)}
                </span>
              </>
            );
            return (
              <motion.li
                key={c.evento_id}
                initial={{ opacity: 0, x: -6 }}
                animate={{ opacity: 1, x: 0 }}
                transition={{ delay: 0.1 + i * 0.03 }}
              >
                {c.aluno_id ? (
                  <Link href={`/alunos/${c.aluno_id}`} className="-mx-1 flex items-center gap-3 rounded-lg px-1 py-2 transition-colors hover:bg-muted/60">
                    {conteudo}
                  </Link>
                ) : (
                  <div className="flex items-center gap-3 py-2">{conteudo}</div>
                )}
              </motion.li>
            );
          })}
          {d.total > d.itens.length && <li className="pt-2 text-xs text-muted-foreground">+ {d.total - d.itens.length} check-ins mais cedo</li>}
        </ul>
      )}
    </Secao>
  );
}
