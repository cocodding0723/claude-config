using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;

namespace Lrm.LocalTests
{
    // 시험 대상 생성은 여기 한 곳. 생성자가 바뀌면 이 파일만 고침.
    // 대상은 타입 이름이 아니라 포트(인터페이스)로 찾음 → 클래스 이동·이름 변경에 시험이 묶이지 않음.
    public static class Build
    {
        private static readonly Dictionary<Type, Func<object>> Fakes = new Dictionary<Type, Func<object>>();

        /// <summary>포트 T 의 가짜 구현을 등록. 대상 생성자가 T 를 요구하면 이것을 넣음.</summary>
        public static void Fake<T>(Func<T> make) where T : class => Fakes[typeof(T)] = () => make();

        public static void Reset() => Fakes.Clear();

        /// <summary>
        /// 포트 T 를 구현한 순수 타입 하나를 찾아 생성. 생성자 인자는 deps → 등록한 가짜 → 기본값 순.
        /// 구현이 0개·여러 개면 이유와 후보를 담아 실패.
        /// </summary>
        /// <param name="deps">생성자에 그대로 넣을 값(형식으로 맞춤)</param>
        public static T Port<T>(params object[] deps) where T : class
        {
            var impls = PureTypes().Where(t => typeof(T).IsAssignableFrom(t) && !t.IsAbstract && !t.IsInterface).ToList();
            if (impls.Count != 1)
            {
                var names = string.Join(", ", impls.Select(t => t.FullName));
                throw new InvalidOperationException($"{typeof(T).Name} 구현 {impls.Count}개({names}) — Port<T>(타입 조건) 대신 With<T>() 로 고를 것");
            }

            return (T)Make(impls[0], deps);
        }

        /// <summary>여러 구현 중 조건에 맞는 하나를 생성.</summary>
        public static T With<T>(Func<Type, bool> pick, params object[] deps) where T : class
        {
            var t = PureTypes().First(x => typeof(T).IsAssignableFrom(x) && !x.IsAbstract && !x.IsInterface && pick(x));
            return (T)Make(t, deps);
        }

        /// <summary>포트가 없는 구체 타입 생성. 생성자 인자 규칙은 Port 와 같음.</summary>
        public static T Make<T>(params object[] deps) where T : class => (T)Make(typeof(T), deps);

        private static IEnumerable<Type> PureTypes()
        {
            var me = typeof(Build).Assembly;
            return me.GetTypes().Where(t => t.Namespace == null || !t.Namespace.StartsWith("Lrm.LocalTests"));
        }

        private static object Make(Type t, object[] deps)
        {
            var ctor = t.GetConstructors().OrderByDescending(c => c.GetParameters().Length).FirstOrDefault()
                       ?? throw new InvalidOperationException($"{t.Name} 공개 생성자 없음");
            var args = ctor.GetParameters().Select(p => Arg(p, deps)).ToArray();
            return ctor.Invoke(args);
        }

        private static object Arg(ParameterInfo p, object[] deps)
        {
            var hit = deps.FirstOrDefault(d => d != null && p.ParameterType.IsInstanceOfType(d));
            if (hit != null)
            {
                return hit;
            }

            if (Fakes.TryGetValue(p.ParameterType, out var make))
            {
                return make();
            }

            return p.HasDefaultValue ? p.DefaultValue : (p.ParameterType.IsValueType ? Activator.CreateInstance(p.ParameterType) : null);
        }
    }
}
