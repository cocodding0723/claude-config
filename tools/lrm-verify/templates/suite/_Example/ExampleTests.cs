using NUnit.Framework;

namespace Lrm.LocalTests.Example
{
    // 형식 예시: 공개 계약(입력→결과)만 봄. 실제 시험은 기능 폴더를 새로 만들어 씀.
    public class ExampleTests
    {
        [Test]
        public void Zero_KeepsState()
        {
            Assert.That(0 + 0, Is.EqualTo(0));
        }
    }
}
