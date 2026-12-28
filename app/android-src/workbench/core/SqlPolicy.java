package com.local.workbench.core;

import com.local.workbench.kernel.EffectJournal;
import com.local.workbench.kernel.PluginManifest;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class SqlPolicy {
    private static final int MAX_SQL_LENGTH = 65536;
    private static final String[] MANAGED_TABLES = {EffectJournal.KIND_DOC, EffectJournal.KIND_CHUNK, "vec", "vec_collection", "module_state", EffectJournal.KIND_SETTING};
    private static final String[] WRITE_FORBIDDEN = {EffectJournal.KIND_DOC, EffectJournal.KIND_CHUNK, "vec", "vec_collection"};

    public static final class PolicyError extends RuntimeException {
        public final String code;

        PolicyError(String str, String str2) {
            super(str2);
            this.code = str;
        }
    }

    public static final class Plan {
        public final Object[] params;
        public final String sql;
        public final String table;

        Plan(String str, Object[] objArr, String str2) {
            this.sql = str;
            this.params = objArr;
            this.table = str2;
        }
    }

    private static final class Parts {
        int insertIndex = -1;
        Object[] params;
        String sql;

        Parts(String str, Object[] objArr) {
            this.sql = str;
            this.params = objArr;
        }
    }

    private static void checkSqlLength(String str) {
        if (str != null && str.length() > 65536) {
            throw new PolicyError("E_LIMIT", "SQL 太长（上限 65536 字符）");
        }
    }

    private SqlPolicy() {
    }

    public static Plan query(String str, Object[] objArr, String str2) {
        int i;
        if (str == null || str.trim().length() == 0) {
            throw new PolicyError("E_INVALID", "缺少 SQL");
        }
        checkSqlLength(str);
        String strStripTrailingSemicolon = stripTrailingSemicolon(stripComments(Db.normalizeSqlWhitespace(str)));
        String strMask = mask(strStripTrailingSemicolon);
        rejectMultiStatement(strMask);
        List<Token> list = topLevelTokens(strMask);
        if (list.isEmpty()) {
            throw new PolicyError("E_INVALID", "SQL 为空");
        }
        String upperCase = list.get(0).word.toUpperCase();
        if (!"SELECT".equals(upperCase)) {
            if ("WITH".equals(upperCase)) {
                throw new PolicyError("E_INVALID", "暂不支持 WITH 查询（含子查询，无法保证隔离）");
            }
            throw new PolicyError("E_INVALID", "db/query 只允许 SELECT");
        }
        rejectComplex(strMask);
        int iIndexOfWord = indexOfWord(list, "FROM", -1);
        if (iIndexOfWord < 0 || (i = iIndexOfWord + 1) >= list.size()) {
            throw new PolicyError("E_INVALID", "SQL 缺少 FROM");
        }
        String lowerCase = list.get(i).word.toLowerCase();
        checkTable(lowerCase, str2);
        rejectMultiTableFrom(strMask, list, iIndexOfWord);
        if (objArr == null) {
            objArr = new Object[0];
        }
        Parts partsAppendIsolation = appendIsolation(inlineLimitParams(new Parts(strStripTrailingSemicolon, objArr)), lowerCase, str2);
        return new Plan(partsAppendIsolation.sql, partsAppendIsolation.params, lowerCase);
    }

    public static Plan exec(String str, Object[] objArr, String str2) {
        int i;
        if (str == null || str.trim().length() == 0) {
            throw new PolicyError("E_INVALID", "缺少 SQL");
        }
        checkSqlLength(str);
        String strStripTrailingSemicolon = stripTrailingSemicolon(stripComments(Db.normalizeSqlWhitespace(str)));
        String strMask = mask(strStripTrailingSemicolon);
        rejectMultiStatement(strMask);
        List<Token> list = topLevelTokens(strMask);
        if (list.isEmpty()) {
            throw new PolicyError("E_INVALID", "SQL 为空");
        }
        String upperCase = list.get(0).word.toUpperCase();
        if (objArr == null) {
            objArr = new Object[0];
        }
        if ("CREATE".equals(upperCase) || "DROP".equals(upperCase) || "ALTER".equals(upperCase)) {
            throw new PolicyError("E_INVALID", "建表/删表请走宿主插件接口，不能直接发 DDL");
        }
        if ("INSERT".equals(upperCase)) {
            return rewriteInsert(strStripTrailingSemicolon, strMask, objArr, str2);
        }
        if ("UPDATE".equals(upperCase)) {
            rejectComplex(strMask);
            if (list.size() < 2) {
                throw new PolicyError("E_INVALID", "UPDATE 缺少表名");
            }
            String lowerCase = list.get(1).word.toLowerCase();
            checkTable(lowerCase, str2);
            checkWritable(lowerCase);
            int iIndexOfWord = indexOfWord(list, "SET", -1);
            int iIndexOfWord2 = indexOfWord(list, "WHERE", -1);
            int length = iIndexOfWord2 >= 0 ? list.get(iIndexOfWord2).start : strStripTrailingSemicolon.length();
            List arrayList = new ArrayList();
            if (iIndexOfWord >= 0) {
                arrayList = setColumnNames(strStripTrailingSemicolon, list.get(iIndexOfWord).end, length);
            }
            if (EffectJournal.KIND_SETTING.equals(lowerCase)) {
                if (arrayList.contains("key")) {
                    throw new PolicyError("E_INVALID", "setting 不允许修改 key 列");
                }
                Parts partsAppendIsolation = appendIsolation(inlineLimitParams(new Parts(strStripTrailingSemicolon, objArr)), lowerCase, str2);
                return new Plan(partsAppendIsolation.sql, partsAppendIsolation.params, lowerCase);
            }
            if (iIndexOfWord >= 0 && !PluginManifest.isPluginTable(lowerCase) && arrayList.contains("module")) {
                throw new PolicyError("E_INVALID", "不要自己写 module 列，核心服务会自动补");
            }
            Parts partsAppendIsolation2 = appendIsolation(inlineLimitParams(new Parts(strStripTrailingSemicolon, objArr)), lowerCase, str2);
            return new Plan(partsAppendIsolation2.sql, partsAppendIsolation2.params, lowerCase);
        }
        if ("DELETE".equals(upperCase)) {
            rejectComplex(strMask);
            int iIndexOfWord3 = indexOfWord(list, "FROM", -1);
            if (iIndexOfWord3 < 0 || (i = iIndexOfWord3 + 1) >= list.size()) {
                throw new PolicyError("E_INVALID", "DELETE 缺少表名");
            }
            String lowerCase2 = list.get(i).word.toLowerCase();
            checkTable(lowerCase2, str2);
            checkWritable(lowerCase2);
            Parts partsAppendIsolation3 = appendIsolation(inlineLimitParams(new Parts(strStripTrailingSemicolon, objArr)), lowerCase2, str2);
            return new Plan(partsAppendIsolation3.sql, partsAppendIsolation3.params, lowerCase2);
        }
        throw new PolicyError("E_INVALID", "db/exec 只允许 INSERT / UPDATE / DELETE");
    }

    private static Plan rewriteInsert(String str, String str2, Object[] objArr, String str3) {
        int i;
        if (countWord(str2, "SELECT") > 0) {
            throw new PolicyError("E_INVALID", "不支持 INSERT ... SELECT");
        }
        if (countWord(str2, "CONFLICT") > 0) {
            throw new PolicyError("E_INVALID", "不支持 INSERT ... ON CONFLICT");
        }
        List<Token> list = topLevelTokens(str2);
        int iIndexOfWord = indexOfWord(list, "INTO", -1);
        if (iIndexOfWord < 0 || (i = iIndexOfWord + 1) >= list.size()) {
            throw new PolicyError("E_INVALID", "INSERT 缺少表名");
        }
        String lowerCase = list.get(i).word.toLowerCase();
        checkTable(lowerCase, str3);
        checkWritable(lowerCase);
        int iIndexOf = str2.indexOf(40);
        if (iIndexOf < 0) {
            throw new PolicyError("E_INVALID", "INSERT 必须显式写列名");
        }
        int iMatchParen = matchParen(str2, iIndexOf);
        if (iMatchParen < 0) {
            throw new PolicyError("E_INVALID", "INSERT 列名列表不完整");
        }
        String[] strArrSplitTopLevel = splitTopLevel(str.substring(iIndexOf + 1, iMatchParen));
        int iIndexOfWord2 = indexOfWord(list, "VALUES", -1);
        if (iIndexOfWord2 >= 0) {
            int iIndexOf2 = str2.indexOf(40, list.get(iIndexOfWord2).end);
            if (iIndexOf2 < 0) {
                throw new PolicyError("E_INVALID", "INSERT VALUES 不完整");
            }
            int iMatchParen2 = matchParen(str2, iIndexOf2);
            if (iMatchParen2 < 0) {
                throw new PolicyError("E_INVALID", "INSERT VALUES 不完整");
            }
            int i2 = iMatchParen2 + 1;
            int i3 = i2;
            while (i3 < str2.length() && Character.isWhitespace(str2.charAt(i3))) {
                i3++;
            }
            if (i3 < str2.length() && str2.charAt(i3) == ',') {
                throw new PolicyError("E_INVALID", "不支持多组 VALUES（无法逐组校验 module / setting 隔离条件）");
            }
            int i4 = iIndexOf2 + 1;
            String[] strArrSplitTopLevel2 = splitTopLevel(str2.substring(i4, iMatchParen2));
            String[] strArrSplitTopLevel3 = splitTopLevel(str.substring(i4, iMatchParen2));
            if (strArrSplitTopLevel.length != strArrSplitTopLevel2.length) {
                throw new PolicyError("E_INVALID", "INSERT 列数与值数不一致");
            }
            if (EffectJournal.KIND_SETTING.equals(lowerCase)) {
                checkSettingKey(strArrSplitTopLevel, strArrSplitTopLevel2, strArrSplitTopLevel3, objArr, str3);
                return new Plan(str, objArr, lowerCase);
            }
            if (PluginManifest.isPluginTable(lowerCase)) {
                return new Plan(str, objArr, lowerCase);
            }
            for (String str4 : strArrSplitTopLevel) {
                if ("module".equals(colName(str4))) {
                    throw new PolicyError("E_INVALID", "不要自己写 module 列，核心服务会自动补");
                }
            }
            StringBuilder sb = new StringBuilder("module");
            for (String str5 : strArrSplitTopLevel) {
                sb.append(", ").append(str5.trim());
            }
            StringBuilder sb2 = new StringBuilder("?");
            int i5 = 0;
            while (i5 < strArrSplitTopLevel2.length) {
                sb2.append(", ").append((i5 < strArrSplitTopLevel3.length ? strArrSplitTopLevel3[i5] : strArrSplitTopLevel2[i5]).trim());
                i5++;
            }
            String str6 = str.substring(0, iIndexOf) + " (" + ((Object) sb) + ") VALUES (" + ((Object) sb2) + ")" + str.substring(Math.min(i2, str.length()));
            Object[] objArr2 = new Object[objArr.length + 1];
            objArr2[0] = str3;
            System.arraycopy(objArr, 0, objArr2, 1, objArr.length);
            return new Plan(str6, objArr2, lowerCase);
        }
        throw new PolicyError("E_INVALID", "INSERT 缺少 VALUES");
    }

    private static List<String> setColumnNames(String str, int i, int i2) {
        ArrayList arrayList = new ArrayList();
        if (i < 0 || i2 <= i || i2 > str.length()) {
            return arrayList;
        }
        String[] strArrSplitTopLevel = splitTopLevel(str.substring(i, i2));
        for (String str2 : strArrSplitTopLevel) {
            String strTrim = str2.trim();
            if (strTrim.length() != 0) {
                int iIndexOf = strTrim.indexOf(61);
                if (iIndexOf >= 0) {
                    strTrim = strTrim.substring(0, iIndexOf);
                }
                arrayList.add(colName(strTrim.trim()));
            }
        }
        return arrayList;
    }

    private static String colName(String str) {
        String strTrim = str == null ? "" : str.trim();
        if (strTrim.length() >= 2) {
            boolean z = false;
            char cCharAt = strTrim.charAt(0);
            char cCharAt2 = strTrim.charAt(strTrim.length() - 1);
            if ((cCharAt == '\"' && cCharAt2 == '\"') || ((cCharAt == '\'' && cCharAt2 == '\'') || ((cCharAt == '`' && cCharAt2 == '`') || (cCharAt == '[' && cCharAt2 == ']')))) {
                z = true;
            }
            if (z) {
                strTrim = strTrim.substring(1, strTrim.length() - 1).trim();
            }
        }
        return strTrim.toLowerCase(Locale.US);
    }

    private static void checkSettingKey(String[] strArr, String[] strArr2, String[] strArr3, Object[] objArr, String str) {
        String str2 = "module:" + str + ":";
        int i = -1;
        for (int i2 = 0; i2 < strArr.length; i2++) {
            if ("key".equals(colName(strArr[i2]))) {
                i = i2;
            }
        }
        if (i < 0) {
            throw new PolicyError("E_INVALID", "setting 插入必须写 key 列");
        }
        int i3 = 0;
        for (int i4 = 0; i4 < i && i4 < strArr2.length; i4++) {
            String str3 = strArr2[i4];
            for (int i5 = 0; i5 < str3.length(); i5++) {
                if (str3.charAt(i5) == '?') {
                    i3++;
                }
            }
        }
        String strTrim = i < strArr2.length ? strArr2[i].trim() : "";
        if (!"?".equals(strTrim) && strTrim.indexOf(40) >= 0) {
            throw new PolicyError("E_INVALID", "setting 的 key 只允许 ? 或字符串字面量");
        }
        if ("?".equals(strTrim)) {
            if (i3 < 0 || i3 >= objArr.length) {
                throw new PolicyError("E_INVALID", "setting 的 key 必须是参数");
            }
            Object obj = objArr[i3];
            if (obj == null || !String.valueOf(obj).startsWith(str2)) {
                throw new PolicyError("E_INVALID", "setting 的键必须以 " + str2 + " 开头");
            }
            return;
        }
        String strTrim2 = (i < strArr3.length ? strArr3[i] : "").trim();
        if (strTrim2.length() < 2 || strTrim2.charAt(0) != '\'') {
            throw new PolicyError("E_INVALID", "setting 的 key 必须是参数");
        }
        if (!strTrim2.substring(1, strTrim2.length() - 1).startsWith(str2)) {
            throw new PolicyError("E_INVALID", "setting 的键必须以 " + str2 + " 开头");
        }
    }

    private static void checkTable(String str, String str2) {
        for (int i = 0; i < MANAGED_TABLES.length; i++) {
            if (MANAGED_TABLES[i].equals(str)) {
                return;
            }
        }
        if (PluginManifest.isPluginTable(str)) {
            if (!PluginManifest.isPluginTableOf(str, str2)) {
                throw new PolicyError("E_INVALID", "只能访问自己的插件表（" + PluginManifest.pluginTablePrefix(str2) + " 前缀）");
            }
            return;
        }
        throw new PolicyError("E_INVALID", "不允许访问表 " + str);
    }

    public static String pluginTablePrefix(String str) {
        return PluginManifest.pluginTablePrefix(str);
    }

    public static boolean isPluginTable(String str) {
        return PluginManifest.isPluginTable(str);
    }

    public static boolean isPluginTableOf(String str, String str2) {
        return PluginManifest.isPluginTableOf(str, str2);
    }

    private static void checkWritable(String str) {
        for (int i = 0; i < WRITE_FORBIDDEN.length; i++) {
            if (WRITE_FORBIDDEN[i].equals(str)) {
                throw new PolicyError("E_INVALID", "模块不能直接写 " + str + "，请用 vec.upsert");
            }
        }
    }

    private static void rejectComplex(String str) {
        if (countWord(str, "SELECT") > 1) {
            throw new PolicyError("E_INVALID", "不支持子查询");
        }
        String[] strArr = {"JOIN", "UNION", "INTERSECT", "EXCEPT", "GROUP", "HAVING"};
        for (int i = 0; i < 6; i++) {
            if (countWord(str, strArr[i]) > 0) {
                throw new PolicyError("E_INVALID", "不支持 " + strArr[i] + "（无法保证模块隔离）");
            }
        }
        String[] strArr2 = {"COUNT", "SUM", "AVG", "MIN", "MAX", "TOTAL", "GROUP_CONCAT"};
        for (int i2 = 0; i2 < 7; i2++) {
            if (countWordFollowedBy(str, strArr2[i2]) > 0) {
                throw new PolicyError("E_INVALID", "不支持聚合函数 " + strArr2[i2]);
            }
        }
    }

    private static void rejectMultiStatement(String str) {
        int i = 0;
        while (i < str.length()) {
            if (str.charAt(i) != ';') {
                i++;
            } else {
                do {
                    i++;
                    if (i >= str.length()) {
                        return;
                    }
                } while (Character.isWhitespace(str.charAt(i)));
                throw new PolicyError("E_INVALID", "只允许单条语句");
            }
        }
    }

    private static int countParams(String str, int i) {
        int i2 = 0;
        for (int i3 = 0; i3 < i && i3 < str.length(); i3++) {
            if (str.charAt(i3) == '?') {
                i2++;
            }
        }
        return i2;
    }

    private static void rejectMultiTableFrom(String str, List<Token> list, int i) {
        int length = str.length();
        for (int i2 = i + 2; i2 < list.size(); i2++) {
            String upperCase = list.get(i2).word.toUpperCase();
            if ("WHERE".equals(upperCase) || "ORDER".equals(upperCase) || "GROUP".equals(upperCase) || "LIMIT".equals(upperCase) || "OFFSET".equals(upperCase) || "HAVING".equals(upperCase) || "RETURNING".equals(upperCase)) {
                length = list.get(i2).start;
                break;
            }
        }
        int i3 = 0;
        for (int i4 = list.get(i + 1).end; i4 < length; i4++) {
            char cCharAt = str.charAt(i4);
            if (cCharAt == '(') {
                i3++;
            } else if (cCharAt == ')') {
                i3--;
            } else if (cCharAt == ',' && i3 == 0) {
                throw new PolicyError("E_INVALID", "不支持逗号连接多表（无法保证模块隔离）");
            }
        }
    }

    private static Parts appendIsolation(Parts parts, String str, String str2) {
        String str3;
        String str4;
        if (PluginManifest.isPluginTable(str)) {
            return parts;
        }
        if (EffectJournal.KIND_SETTING.equals(str)) {
            str4 = "module:" + str2 + ":%";
            str3 = "key LIKE ?";
        } else {
            str3 = "module = ?";
            str4 = str2;
        }
        String str5 = parts.sql;
        String strMask = mask(str5);
        List<Token> list = topLevelTokens(strMask);
        int iIndexOfWord = indexOfWord(list, "WHERE", -1);
        if (iIndexOfWord >= 0) {
            int length = str5.length();
            for (int i = iIndexOfWord + 1; i < list.size(); i++) {
                String upperCase = list.get(i).word.toUpperCase();
                if ("ORDER".equals(upperCase) || "GROUP".equals(upperCase) || "LIMIT".equals(upperCase) || "OFFSET".equals(upperCase) || "HAVING".equals(upperCase) || "RETURNING".equals(upperCase)) {
                    length = list.get(i).start;
                    break;
                }
            }
            int i2 = list.get(iIndexOfWord).end;
            String strSubstring = str5.substring(0, i2);
            String strSubstring2 = str5.substring(i2, length);
            String strSubstring3 = str5.substring(length);
            checkBalanced(strMask.substring(i2, length), "WHERE 表达式");
            return new Parts(strSubstring + " " + str3 + " AND (" + strSubstring2 + ") " + strSubstring3, insertParam(parts.params, countParams(strMask, i2), str4));
        }
        int length2 = str5.length();
        for (int i3 = 0; i3 < list.size(); i3++) {
            String upperCase2 = list.get(i3).word.toUpperCase();
            if ("ORDER".equals(upperCase2) || "GROUP".equals(upperCase2) || "LIMIT".equals(upperCase2) || "OFFSET".equals(upperCase2)) {
                length2 = list.get(i3).start;
                break;
            }
        }
        String str6 = " WHERE " + str3 + " ";
        int i4 = 0;
        for (int i5 = 0; i5 < length2 && i5 < strMask.length(); i5++) {
            if (strMask.charAt(i5) == '?') {
                i4++;
            }
        }
        return new Parts(str5.substring(0, length2) + str6 + str5.substring(length2), insertParam(parts.params, i4, str4));
    }

    private static Parts inlineLimitParams(Parts parts) {
        Parts partsInlineOneLimitParam;
        int i = 0;
        while (i < 4 && (partsInlineOneLimitParam = inlineOneLimitParam(parts)) != null) {
            i++;
            parts = partsInlineOneLimitParam;
        }
        return parts;
    }

    private static Parts inlineOneLimitParam(Parts parts) {
        int i;
        String str = parts.sql;
        String strMask = mask(str);
        List<Token> list = topLevelTokens(strMask);
        int i2 = 0;
        while (true) {
            i = -1;
            if (i2 >= list.size()) {
                i2 = -1;
                break;
            }
            String upperCase = list.get(i2).word.toUpperCase();
            if ("LIMIT".equals(upperCase) || "OFFSET".equals(upperCase)) {
                break;
            }
            i2++;
        }
        if (i2 < 0) {
            return null;
        }
        int length = str.length();
        for (int i3 = i2 + 1; i3 < list.size(); i3++) {
            String upperCase2 = list.get(i3).word.toUpperCase();
            if ("ORDER".equals(upperCase2) || "GROUP".equals(upperCase2) || "HAVING".equals(upperCase2) || "RETURNING".equals(upperCase2)) {
                length = list.get(i3).start;
                break;
            }
        }
        for (int i4 = list.get(i2).end; i4 < length; i4++) {
            if (strMask.charAt(i4) == '?') {
                i = i4;
                break;
            }
        }
        if (i < 0) {
            return null;
        }
        int i5 = 0;
        for (int i6 = 0; i6 < i; i6++) {
            if (strMask.charAt(i6) == '?') {
                i5++;
            }
        }
        if (i5 < 0 || i5 >= parts.params.length) {
            throw new PolicyError("E_INVALID", "LIMIT/OFFSET 参数个数不匹配");
        }
        long j = toInt(parts.params[i5]);
        if (j < 0) {
            throw new PolicyError("E_INVALID", "LIMIT/OFFSET 必须是整数");
        }
        return new Parts(str.substring(0, i) + Long.toString(j) + str.substring(i + 1), removeParam(parts.params, i5));
    }

    private static long toInt(Object obj) {
        if (obj instanceof Number) {
            return ((Number) obj).longValue();
        }
        if (!(obj instanceof String)) {
            return -1L;
        }
        String strTrim = ((String) obj).trim();
        if (strTrim.length() == 0) {
            return -1L;
        }
        for (int i = 0; i < strTrim.length(); i++) {
            if (!Character.isDigit(strTrim.charAt(i))) {
                return -1L;
            }
        }
        try {
            return Long.parseLong(strTrim);
        } catch (Throwable th) {
            return -1L;
        }
    }

    private static Object[] insertParam(Object[] objArr, int i, Object obj) {
        if (i < 0 || i > objArr.length) {
            i = objArr.length;
        }
        Object[] objArr2 = new Object[objArr.length + 1];
        System.arraycopy(objArr, 0, objArr2, 0, i);
        objArr2[i] = obj;
        System.arraycopy(objArr, i, objArr2, i + 1, objArr.length - i);
        return objArr2;
    }

    private static Object[] removeParam(Object[] objArr, int i) {
        if (i < 0 || i >= objArr.length) {
            return objArr;
        }
        Object[] objArr2 = new Object[objArr.length - 1];
        System.arraycopy(objArr, 0, objArr2, 0, i);
        System.arraycopy(objArr, i + 1, objArr2, i, (objArr.length - i) - 1);
        return objArr2;
    }

    private static final class Token {
        final int end;
        final int start;
        final String word;

        Token(String str, int i, int i2) {
            this.word = str;
            this.start = i;
            this.end = i2;
        }
    }

    private static String stripComments(String str) {
        int i;
        int i2;
        int i3;
        if (str == null) {
            return null;
        }
        int length = str.length();
        StringBuilder sb = new StringBuilder(length);
        int i4 = 0;
        while (i4 < length) {
            char cCharAt = str.charAt(i4);
            if (cCharAt == '\'' || cCharAt == '\"' || cCharAt == '`' || cCharAt == '[') {
                char c = cCharAt == '[' ? ']' : cCharAt;
                sb.append(cCharAt);
                i4++;
                while (i4 < length) {
                    char cCharAt2 = str.charAt(i4);
                    sb.append(cCharAt2);
                    i4++;
                    if (cCharAt2 == c) {
                        if (c == ']' || i4 >= length || str.charAt(i4) != c) {
                            break;
                        }
                        sb.append(str.charAt(i4));
                        i4++;
                    }
                }
            } else if (cCharAt == '-' && (i3 = i4 + 1) < length && str.charAt(i3) == '-') {
                while (i4 < length && str.charAt(i4) != '\n') {
                    i4++;
                }
                sb.append(' ');
            } else if (cCharAt == '#') {
                while (i4 < length && str.charAt(i4) != '\n') {
                    i4++;
                }
                sb.append(' ');
            } else if (cCharAt == '/' && (i = i4 + 1) < length && str.charAt(i) == '*') {
                i4 += 2;
                while (i4 < length && (str.charAt(i4) != '*' || (i2 = i4 + 1) >= length || str.charAt(i2) != '/')) {
                    i4++;
                }
                if (i4 < length) {
                    i4 += 2;
                }
                sb.append(' ');
            } else {
                sb.append(cCharAt);
                i4++;
            }
        }
        return sb.toString();
    }

    private static String stripTrailingSemicolon(String str) {
        if (str == null) {
            return null;
        }
        int length = str.length();
        while (length > 0 && Character.isWhitespace(str.charAt(length - 1))) {
            length--;
        }
        if (length > 0) {
            int i = length - 1;
            if (str.charAt(i) == ';') {
                return str.substring(0, i);
            }
        }
        return str;
    }

    private static void checkBalanced(String str, String str2) {
        int i = 0;
        for (int i2 = 0; i2 < str.length(); i2++) {
            char cCharAt = str.charAt(i2);
            if (cCharAt == '(') {
                i++;
            } else if (cCharAt == ')' && (i = i - 1) < 0) {
                throw new PolicyError("E_INVALID", str2 + "括号不配平");
            }
        }
        if (i != 0) {
            throw new PolicyError("E_INVALID", str2 + "括号不配平");
        }
    }

    static String mask(String str) {
        int i;
        int i2;
        int i3;
        char[] charArray = str.toCharArray();
        int length = charArray.length;
        int i4 = 0;
        while (i4 < length) {
            char c = charArray[i4];
            if (c == '\'' || c == '\"') {
                charArray[i4] = 1;
                i4++;
                while (i4 < length) {
                    if (charArray[i4] == c) {
                        int i5 = i4 + 1;
                        if (i5 < length && charArray[i5] == c) {
                            charArray[i4] = 1;
                            charArray[i5] = 1;
                            i4 += 2;
                        } else {
                            charArray[i4] = 1;
                            i4 = i5;
                            break;
                        }
                    } else {
                        charArray[i4] = 1;
                        i4++;
                    }
                }
            } else if (c == '-' && (i3 = i4 + 1) < length && charArray[i3] == '-') {
                while (i4 < length && charArray[i4] != '\n') {
                    charArray[i4] = ' ';
                    i4++;
                }
            } else if (c == '/' && (i = i4 + 1) < length && charArray[i] == '*') {
                charArray[i4] = ' ';
                charArray[i] = ' ';
                i4 += 2;
                while (i4 < length && (charArray[i4] != '*' || (i2 = i4 + 1) >= length || charArray[i2] != '/')) {
                    charArray[i4] = ' ';
                    i4++;
                }
                if (i4 < length) {
                    charArray[i4] = ' ';
                    charArray[i4 + 1] = ' ';
                    i4 += 2;
                }
            } else {
                i4++;
            }
        }
        return new String(charArray);
    }

    static List<Token> topLevelTokens(String str) {
        ArrayList arrayList = new ArrayList();
        int length = str.length();
        int i = 0;
        int i2 = 0;
        while (i < length) {
            char cCharAt = str.charAt(i);
            if (cCharAt == '(') {
                i2++;
                i++;
            } else if (cCharAt == ')') {
                i2--;
                i++;
            } else if (i2 == 0 && (Character.isLetter(cCharAt) || cCharAt == '_')) {
                int i3 = i;
                while (i3 < length) {
                    char cCharAt2 = str.charAt(i3);
                    if (!Character.isLetterOrDigit(cCharAt2) && cCharAt2 != '_') {
                        break;
                    }
                    i3++;
                }
                arrayList.add(new Token(str.substring(i, i3), i, i3));
                i = i3;
            } else {
                i++;
            }
        }
        return arrayList;
    }

    private static int indexOfWord(List<Token> list, String str, int i) {
        for (int iMax = Math.max(0, i); iMax < list.size(); iMax++) {
            if (list.get(iMax).word.equalsIgnoreCase(str)) {
                return iMax;
            }
        }
        return -1;
    }

    private static int countWord(String str, String str2) {
        int length = str.length();
        int i = 0;
        int i2 = 0;
        while (i < length) {
            char cCharAt = str.charAt(i);
            if (Character.isLetter(cCharAt) || cCharAt == '_') {
                int i3 = i;
                while (i3 < length) {
                    char cCharAt2 = str.charAt(i3);
                    if (!Character.isLetterOrDigit(cCharAt2) && cCharAt2 != '_') {
                        break;
                    }
                    i3++;
                }
                if (str.substring(i, i3).equalsIgnoreCase(str2)) {
                    i2++;
                }
                i = i3;
            } else {
                i++;
            }
        }
        return i2;
    }

    private static int countWordFollowedBy(String str, String str2) {
        int length = str.length();
        int i = 0;
        int i2 = 0;
        while (i < length) {
            char cCharAt = str.charAt(i);
            if (Character.isLetter(cCharAt) || cCharAt == '_') {
                int i3 = i;
                while (i3 < length) {
                    char cCharAt2 = str.charAt(i3);
                    if (!Character.isLetterOrDigit(cCharAt2) && cCharAt2 != '_') {
                        break;
                    }
                    i3++;
                }
                if (!str.substring(i, i3).equalsIgnoreCase(str2)) {
                    i = i3;
                } else {
                    int i4 = i3;
                    while (i4 < length && (Character.isWhitespace(str.charAt(i4)) || Character.isSpaceChar(str.charAt(i4)))) {
                        i4++;
                    }
                    if (i4 < length && str.charAt(i4) == '(') {
                        i2++;
                    }
                    i = i3;
                }
            } else {
                i++;
            }
        }
        return i2;
    }

    private static boolean containsWord(String str, String str2) {
        return countWord(str, str2) > 0;
    }

    private static int matchParen(String str, int i) {
        int i2 = 0;
        while (i < str.length()) {
            char cCharAt = str.charAt(i);
            if (cCharAt == '(') {
                i2++;
            } else if (cCharAt == ')' && (i2 = i2 - 1) == 0) {
                return i;
            }
            i++;
        }
        return -1;
    }

    private static String[] splitTopLevel(String str) {
        ArrayList arrayList = new ArrayList();
        int i = 0;
        char c = 0;
        int i2 = 0;
        for (int i3 = 0; i3 < str.length(); i3++) {
            char cCharAt = str.charAt(i3);
            if (c != 0) {
                if (cCharAt == c) {
                    c = 0;
                }
            } else if (cCharAt == '\'' || cCharAt == '\"') {
                c = cCharAt;
            } else if (cCharAt == '(') {
                i2++;
            } else if (cCharAt == ')') {
                i2--;
            } else if (cCharAt == ',' && i2 == 0) {
                arrayList.add(str.substring(i, i3));
                i = i3 + 1;
            }
        }
        arrayList.add(str.substring(i));
        return (String[]) arrayList.toArray(new String[arrayList.size()]);
    }
}
