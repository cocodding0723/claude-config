using UnityEditor;
using UnityEditor.Compilation;
using UnityEngine;

namespace FsrLocal
{
    // EditorPrefs 는 이 맥의 모든 Unity 프로젝트가 함께 써서 건드리지 않음.
    // 두 값 모두 이 에디터 실행에만 적용되므로 폴더를 지우고 에디터를 다시 켜면 원래대로 돌아감
    [InitializeOnLoad]
    internal static class FsrLocalSession
    {
        static FsrLocalSession()
        {
            // 배치 모드 테스트·빌드의 컴파일 조건은 바꾸지 않음
            if (Application.isBatchMode)
            {
                return;
            }

            // 막음 횟수가 도메인 리로드 뒤에 쌓이지 않게 리로드 직전에 되돌림
            AssetDatabase.DisallowAutoRefresh();
            AssemblyReloadEvents.beforeAssemblyReload += AssetDatabase.AllowAutoRefresh;

            // delayCall 은 에디터가 뒤에 있으면 불리지 않아 플레이 시작 뒤로 밀림
            EditorApplication.update += UseDebugOptimization;
            Debug.Log("[fsr-local] 켜짐: 자동 새로고침 막음, 코드 최적화 Debug. 플레이 밖 변경은 Cmd+R");
        }

        // Release 에서는 인라인된 작은 함수의 변경이 조용히 반영되지 않음
        private static void UseDebugOptimization()
        {
            // 플레이 중에 바꾸면 재컴파일로 FSR 상태가 날아가므로 편집 상태까지 기다림
            if (EditorApplication.isPlayingOrWillChangePlaymode || EditorApplication.isCompiling || EditorApplication.isUpdating)
            {
                return;
            }

            EditorApplication.update -= UseDebugOptimization;
            if (CompilationPipeline.codeOptimization != CodeOptimization.Debug)
            {
                CompilationPipeline.codeOptimization = CodeOptimization.Debug;
            }
        }
    }
}
