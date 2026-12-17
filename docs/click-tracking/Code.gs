/** 클릭 집계 웹앱 (선택). 구글 시트에 [시각, slug, dsp, 프로필]만 기록 — IP·쿠키·개인정보 저장 안 함.
 *  설치: TODO_HUMAN.md 4번. 시트 맨 위 탭 이름은 "clicks". */
function doPost(e) {
  try {
    var d = JSON.parse(e.postData.contents);
    SpreadsheetApp.getActiveSpreadsheet().getSheetByName("clicks")
      .appendRow([new Date(), String(d.slug || "").slice(0, 80), String(d.dsp || "").slice(0, 30), String(d.profile || "").slice(0, 10)]);
  } catch (err) {}
  return ContentService.createTextOutput("ok");
}
