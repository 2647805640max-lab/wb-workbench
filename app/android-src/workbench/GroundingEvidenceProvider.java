package com.local.workbench;

import com.local.workbench.pipeline.Evidence;
import com.local.workbench.pipeline.PayloadGuard;
import com.local.workbench.pipeline.RetrievalService;
import java.util.ArrayList;
import java.util.List;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class GroundingEvidenceProvider implements RetrievalService.Provider, PayloadGuard.GuardAware {
    private final ThreadLocal<PayloadGuard.Report> lastReport = new ThreadLocal<>();

    @Override // com.local.workbench.pipeline.RetrievalService.Provider
    public List<Evidence> retrieve(String str, boolean z) {
        List<Grounding.Source> list;
        int i;
        List<Grounding.Source> listRetrieve = Grounding.retrieve(str, z, Grounding.timeWindowFor(str));
        ArrayList arrayList = new ArrayList();
        PayloadGuard.Report report = new PayloadGuard.Report();
        this.lastReport.set(report);
        if (listRetrieve == null) {
            return arrayList;
        }
        PayloadGuard.Options optionsDefaults = PayloadGuard.Options.defaults();
        int i2 = 0;
        while (i2 < listRetrieve.size()) {
            Grounding.Source source = listRetrieve.get(i2);
            if (source == null) {
                list = listRetrieve;
                i = i2;
            } else {
                list = listRetrieve;
                ArrayList arrayList2 = arrayList;
                i = i2;
                PayloadGuard.Verdict verdictGuardEvidence = PayloadGuard.guardEvidence(new Evidence(source.chunkId, (source.sourceId == null || source.sourceId.length() == 0) ? source.ref : source.sourceId, source.kind, source.title, source.ref, source.text, source.score, "", source.publishedAt), optionsDefaults);
                report.checked++;
                if (!verdictGuardEvidence.accept) {
                    if (verdictGuardEvidence.typeMismatch) {
                        report.rejectedType++;
                    } else {
                        report.rejectedDanger++;
                    }
                    report.addReason(verdictGuardEvidence.reason);
                    arrayList = arrayList2;
                } else {
                    arrayList = arrayList2;
                    arrayList.add(verdictGuardEvidence.evidence);
                }
            }
            i2 = i + 1;
            listRetrieve = list;
        }
        return arrayList;
    }

    @Override // com.local.workbench.pipeline.PayloadGuard.GuardAware
    public PayloadGuard.Report guardReport() {
        return this.lastReport.get();
    }
}
