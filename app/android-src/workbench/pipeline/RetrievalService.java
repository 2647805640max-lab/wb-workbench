package com.local.workbench.pipeline;

import com.local.workbench.core.Core;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class RetrievalService {
    public static final String DEFAULT_ROOT = "/sdcard/Documents/DSH-Notes";
    public static final int MAX_SOURCES = 6;
    private final RetrievalCache cache;
    private final PayloadGuard.Options guardOptions;
    private final Provider provider;
    private final ScopeFilter scopeFilter;

    public interface Provider {
        List<Evidence> retrieve(String str, boolean z);
    }

    public interface ScopeFilter {
        boolean allow(String str, String str2);
    }

    public RetrievalService(Provider provider) {
        this(provider, new RetrievalCache(), null);
    }

    public RetrievalService(Provider provider, RetrievalCache retrievalCache) {
        this(provider, retrievalCache, null);
    }

    public RetrievalService(Provider provider, RetrievalCache retrievalCache, ScopeFilter scopeFilter) {
        this(provider, retrievalCache, scopeFilter, null);
    }

    public RetrievalService(Provider provider, RetrievalCache retrievalCache, ScopeFilter scopeFilter, PayloadGuard.Options options) {
        this.provider = provider;
        this.cache = retrievalCache == null ? new RetrievalCache() : retrievalCache;
        this.scopeFilter = scopeFilter == null ? new VaultScopeFilter() : scopeFilter;
        this.guardOptions = options == null ? PayloadGuard.Options.defaults() : options;
    }

    public EvidencePack retrieve(String str, boolean z) {
        long jCurrentTimeMillis = System.currentTimeMillis();
        String strNormalizeQuestion = normalizeQuestion(str);
        EvidencePack.Stats stats = new EvidencePack.Stats();
        String strKey = RetrievalCache.key(strNormalizeQuestion, z);
        RetrievalCache.Entry entry = this.cache.get(strKey);
        if (entry != null) {
            stats.cached = true;
            stats.candidates = entry.candidates;
            stats.kept = entry.sources.size();
            stats.filteredByScope = entry.filteredByScope;
            if (entry.guard != null) {
                stats.rejectedByType = entry.guard.rejectedType;
                stats.rejectedByDanger = entry.guard.rejectedDanger;
                stats.rejectedByGuard = entry.guard.rejectedType + entry.guard.rejectedDanger;
                stats.truncatedByGuard = entry.guard.truncated;
                stats.flaggedByGuard = entry.guard.flagged;
                stats.droppedOverLimit = entry.guard.droppedOverLimit;
                stats.missingFields = entry.guard.missingFields;
                stats.guardReasons = entry.guard.reasonText();
            }
            stats.answerTokenBudget = entry.sources.isEmpty() ? 0 : AnswerPolicy.answerTokenBudget(evidenceChars(entry.sources), strNormalizeQuestion.length());
            stats.totalMs = System.currentTimeMillis() - jCurrentTimeMillis;
            return new EvidencePack(strNormalizeQuestion, entry.sources, stats, "grounded");
        }
        long jCurrentTimeMillis2 = System.currentTimeMillis();
        try {
            if (this.provider == null) {
                throw new IllegalStateException("no provider");
            }
            List<Evidence> listRetrieve = this.provider.retrieve(strNormalizeQuestion, z);
            stats.embedMs = System.currentTimeMillis() - jCurrentTimeMillis2;
            stats.candidates = listRetrieve == null ? 0 : listRetrieve.size();
            long jCurrentTimeMillis3 = System.currentTimeMillis();
            TrimResult trimResultTrim = trim(listRetrieve, stats);
            List<Evidence> list = trimResultTrim.kept;
            stats.searchMs = System.currentTimeMillis() - jCurrentTimeMillis3;
            stats.kept = list.size();
            stats.answerTokenBudget = list.isEmpty() ? 0 : AnswerPolicy.answerTokenBudget(evidenceChars(list), strNormalizeQuestion.length());
            if (!list.isEmpty()) {
                this.cache.put(strKey, list, stats.candidates, stats.filteredByScope, trimResultTrim.guard);
            }
            stats.totalMs = System.currentTimeMillis() - jCurrentTimeMillis;
            return new EvidencePack(strNormalizeQuestion, list, stats, "grounded");
        } catch (Throwable th) {
            stats.embedMs = System.currentTimeMillis() - jCurrentTimeMillis2;
            stats.error = briefError(th);
            stats.totalMs = System.currentTimeMillis() - jCurrentTimeMillis;
            return EvidencePack.empty(strNormalizeQuestion, stats);
        }
    }

    public RetrievalCache cache() {
        return this.cache;
    }

    /* JADX WARN: Code duplicated, block: B:72:0x01e2  */
    private TrimResult trim(List<Evidence> list, EvidencePack.Stats stats) {
        String strRedact;
        String str;
        boolean z;
        String str2;
        PayloadGuard.Report reportGuardReport;
        ArrayList arrayList = new ArrayList();
        PayloadGuard.Report report = new PayloadGuard.Report();
        if (list == null) {
            return new TrimResult(arrayList, report);
        }
        HashSet hashSet = new HashSet();
        ArrayList arrayList2 = new ArrayList();
        int i = 0;
        for (int i2 = 0; i2 < list.size(); i2++) {
            Evidence evidence = list.get(i2);
            if (evidence != null) {
                String str3 = evidence.kind + "|" + trimText(evidence.title, 40) + "|" + trimText(evidence.ref, 60);
                if (!hashSet.contains(str3)) {
                    hashSet.add(str3);
                    if (!this.scopeFilter.allow((evidence.sourceId == null || evidence.sourceId.length() == 0) ? evidence.ref : evidence.sourceId, evidence.kind)) {
                        if (stats != null) {
                            stats.filteredByScope++;
                        }
                    } else {
                        arrayList2.add(evidence);
                    }
                }
            }
        }
        PayloadGuard.Result resultGuard = PayloadGuard.guard(arrayList2, this.guardOptions);
        PayloadGuard.Report report2 = resultGuard.report;
        report.checked = report2.checked;
        report.rejectedType = report2.rejectedType;
        report.rejectedDanger = report2.rejectedDanger;
        report.flagged = report2.flagged;
        report.truncated = report2.truncated;
        report.droppedOverLimit = report2.droppedOverLimit;
        report.missingFields = report2.missingFields;
        for (int i3 = 0; i3 < report2.reasons.size(); i3++) {
            report.reasons.add(report2.reasons.get(i3));
        }
        if ((this.provider instanceof PayloadGuard.GuardAware) && (reportGuardReport = ((PayloadGuard.GuardAware) this.provider).guardReport()) != null) {
            report.rejectedType += reportGuardReport.rejectedType;
            report.rejectedDanger += reportGuardReport.rejectedDanger;
            for (int i4 = 0; i4 < reportGuardReport.reasons.size(); i4++) {
                report.reasons.add(reportGuardReport.reasons.get(i4));
            }
        }
        if (stats != null) {
            stats.rejectedByType = report.rejectedType;
            stats.rejectedByDanger = report.rejectedDanger;
            stats.rejectedByGuard = report.rejectedType + report.rejectedDanger;
            stats.truncatedByGuard = report.truncated;
            stats.flaggedByGuard = report.flagged;
            stats.droppedOverLimit = report.droppedOverLimit;
            stats.missingFields = report.missingFields;
            stats.guardReasons = report.reasonText();
        }
        int length = 1200;
        int i5 = 0;
        while (i5 < resultGuard.accepted.size()) {
            Evidence evidence2 = resultGuard.accepted.get(i5);
            if (evidence2 != null && (strRedact = Redactor.redact(evidence2.text)) != null && strRedact.length() != 0) {
                boolean z2 = evidence2.truncated;
                if (strRedact.length() > 300) {
                    strRedact = strRedact.substring(i, 299) + "…";
                    z2 = true;
                }
                if (strRedact.length() <= length) {
                    str = strRedact;
                    z = z2;
                } else {
                    if (length < 41) {
                        break;
                    }
                    str = strRedact.substring(i, length - 1) + "…";
                    z = true;
                }
                length -= str.length();
                String str4 = evidence2.flags;
                if (z) {
                    String str5 = PayloadGuard.FLAG_TRUNCATED;
                    if (str4.indexOf(PayloadGuard.FLAG_TRUNCATED) < 0) {
                        if (str4.length() != 0) {
                            str5 = str4 + "," + PayloadGuard.FLAG_TRUNCATED;
                        }
                        str2 = str5;
                    } else {
                        str2 = str4;
                    }
                } else {
                    str2 = str4;
                }
                arrayList.add(new Evidence(evidence2.id, evidence2.sourceId, evidence2.kind, evidence2.title, evidence2.ref, str, evidence2.score, Redactor.checksum(str), evidence2.time, z, str2));
            }
            i5++;
            resultGuard = resultGuard;
            i = 0;
        }
        return new TrimResult(arrayList, report);
    }

    private static final class TrimResult {
        final PayloadGuard.Report guard;
        final List<Evidence> kept;

        TrimResult(List<Evidence> list, PayloadGuard.Report report) {
            this.kept = list;
            this.guard = report;
        }
    }

    private static int evidenceChars(List<Evidence> list) {
        if (list == null) {
            return 0;
        }
        int length = 0;
        for (int i = 0; i < list.size(); i++) {
            Evidence evidence = list.get(i);
            if (evidence != null && evidence.text != null) {
                length += evidence.text.length();
            }
        }
        return length;
    }

    public static String normalizeQuestion(String str) {
        if (str == null) {
            return "";
        }
        String strTrim = str.replaceAll("\\s+", " ").trim();
        if (strTrim.length() > 300) {
            return strTrim.substring(0, 299) + "…";
        }
        return strTrim;
    }

    private static String trimText(String str, int i) {
        if (str == null) {
            return "";
        }
        String strTrim = str.replace("\r\n", "\n").replace('\r', '\n').replaceAll("\\s+", " ").trim();
        if (i <= 0) {
            return "";
        }
        if (strTrim.length() <= i) {
            return strTrim;
        }
        return i == 1 ? strTrim.substring(0, 1) : strTrim.substring(0, i - 1) + "…";
    }

    private static String briefError(Throwable th) {
        if (th == null) {
            return "unknown error";
        }
        String message = th.getMessage();
        String simpleName = th.getClass().getSimpleName();
        if (message != null && message.length() != 0) {
            simpleName = simpleName + ": " + message;
        }
        String strTrim = simpleName.replaceAll("\\s+", " ").trim();
        return strTrim.length() > 120 ? strTrim.substring(0, 119) + "…" : strTrim;
    }

    static final class VaultScopeFilter implements ScopeFilter {
        VaultScopeFilter() {
        }

        @Override // com.local.workbench.pipeline.RetrievalService.ScopeFilter
        public boolean allow(String str, String str2) {
            List<String> listAllowedRoots;
            if (str == null || str.length() == 0 || "news".equals(str2) || (listAllowedRoots = allowedRoots()) == null || listAllowedRoots.isEmpty()) {
                return true;
            }
            for (int i = 0; i < listAllowedRoots.size(); i++) {
                String str3 = listAllowedRoots.get(i);
                if (str3 != null && str3.length() != 0 && str.startsWith(str3)) {
                    return true;
                }
            }
            return false;
        }

        private static List<String> allowedRoots() {
            List<String> listRootPaths = null;
            try {
                Core core = Core.get();
                if (core != null && core.vault() != null) {
                    listRootPaths = core.vault().rootPaths();
                }
            } catch (Throwable th) {
            }
            if (listRootPaths == null || listRootPaths.isEmpty()) {
                ArrayList arrayList = new ArrayList();
                arrayList.add(RetrievalService.DEFAULT_ROOT);
                return arrayList;
            }
            return listRootPaths;
        }
    }
}
